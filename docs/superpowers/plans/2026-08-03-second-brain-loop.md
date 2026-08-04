# Second-Brain Recall Loop Implementation Plan

> For agentic workers: REQUIRED SUB-SKILL: Use superpowers:executing-plans to execute this plan task by task.

**Goal:** Turn the governed vault into a usable second brain: retrieve the right canonical notes first, expose related and conflicting knowledge, surface freshness gaps, and propose links or MOCs without silently mutating the vault.

**Architecture:** Phase 2 consumes the governance kernel's policy, validator, router, transaction manifest, and link capability interfaces. A deterministic local index ranks notes by owner and path before lexical similarity. Recall returns a small evidence packet. Link, freshness, conflict, and MOC modules produce advisory plans that can be accepted and applied only through a capability-scoped manifest.

**Tech Stack:** Python 3 standard library, unittest, Markdown frontmatter, existing Codex hook protocol. No remote embeddings, network calls, or third-party runtime dependency.

## Dependencies and boundaries

- Source repository: C:/Users/11245/.claude/plugins/obsidian-suite
- Phase 1 plan must be complete before Phase 2 implementation begins.
- Target vault: D:/ObsidianWorkSpace/workspace; all real-vault tests are read-only.
- Recall reads index files and MOCs first, then at most 3–8 canonical or related notes.
- Link suggestions are capped at 5 and include reasons.
- Advisory is the default. No automatic merge, archive, delete, or reorder.
- Any applied backlink or MOC change must be represented by a Phase 1 transaction manifest.
- Four-quadrant context is attached to the query and event, never silently inferred into note frontmatter.

## Test commands

Run from C:/Users/11245/.claude/plugins/obsidian-suite.

~~~text
py -3 -X utf8 -m unittest discover -s tests -t .
py -3 -X utf8 -m unittest tests.unit.test_recall tests.unit.test_recall_ranker
py -3 -X utf8 -m unittest tests.unit.test_linker tests.unit.test_freshness tests.unit.test_moc
py -3 -X utf8 -m unittest tests.hook.test_recall_hooks tests.integration.test_recall_real_vault
git diff --check
codegraph sync
~~~

The real-vault command skips without OBSIDIAN_VAULT_PATH and never writes.

---

## Task 1: Define the recall query and evidence packet

**Files**

- Create C:/Users/11245/.claude/plugins/obsidian-suite/hooks/lib/recall.py
- Create C:/Users/11245/.claude/plugins/obsidian-suite/skills/recall/SKILL.md
- Create C:/Users/11245/.claude/plugins/obsidian-suite/tests/unit/test_recall.py

**Interfaces**

~~~python
parse_recall_query(prompt: str, context: dict | None = None) -> dict
build_vault_snapshot(vault_root: str) -> dict
recall(vault_root: str, query: dict, limit: int = 8) -> dict
~~~

The parse_recall_query function returns intent, keywords, owner, project, deadline, requested_kind, quadrant, and missing_context. It recognizes Chinese and English recall signals such as “之前的决策”, “相关笔记”, “上次”, “decision”, “related”, and “last time”. It never asks a question when the common-known quadrant already supplies target, background, deliverable, and boundary.

The build_vault_snapshot function reads Markdown metadata, wikilinks, MOCs, INDEX files, and policy state. It returns a deterministic snapshot digest and excludes hidden runtime state and reparse points.

The recall function returns:

~~~json
{
  "canonical": [],
  "related": [],
  "freshness": [],
  "conflicts": [],
  "gaps": [],
  "query": {},
  "snapshot_digest": "",
  "read_budget": 8
}
~~~

Each item contains path, title, kind, owner, score, reason, freshness_status, and source_layer. The function is pure with respect to the vault: it reads only.

**TDD sequence**

1. Add tests for common-known context, missing owner, Chinese and English triggers, explicit project, requested kind, maximum limit, empty vault, malformed note, and deterministic snapshot digest.
2. Run the focused command and confirm the module is absent.
3. Implement query parsing, snapshot building, and evidence packet shape.
4. Run focused tests and then the full suite.

---

## Task 2: Implement deterministic canonical ranking

**Files**

- Create C:/Users/11245/.claude/plugins/obsidian-suite/hooks/lib/recall_ranker.py
- Create C:/Users/11245/.claude/plugins/obsidian-suite/tests/unit/test_recall_ranker.py
- Extend C:/Users/11245/.claude/plugins/obsidian-suite/tests/unit/test_recall.py

**Interfaces**

~~~python
score_note(note_meta: dict, query: dict) -> float
rank_candidates(notes: list[dict], query: dict, limit: int = 8) -> list[dict]
~~~

Ranking precedence is deterministic:

1. exact owner and project path;
2. explicit wikilink or MOC membership;
3. kind and intent match;
4. source and confidence;
5. freshness window;
6. lexical title and body terms;
7. stable path tie-break.

The score breakdown is returned with each result so the user can audit why a note was selected. Canonical candidates are the highest-ranked valid notes with an active or draft status; archived or superseded notes appear only as historical context.

**TDD sequence**

1. Create a 30-case ranking fixture with expected top-3 paths.
2. Add tests for tie-breaks, archived notes, stale decisions, explicit MOC links, and missing owner.
3. Run tests before implementation and verify failure.
4. Implement scoring with no random values and no network access.
5. Assert Top-3 canonical accuracy is at least 90 percent on the fixture.

---

## Task 3: Add link suggestions with reasons and reciprocity checks

**Files**

- Create C:/Users/11245/.claude/plugins/obsidian-suite/hooks/lib/linker.py
- Modify C:/Users/11245/.claude/plugins/obsidian-suite/skills/link/SKILL.md
- Create C:/Users/11245/.claude/plugins/obsidian-suite/tests/unit/test_linker.py

**Interface**

~~~python
suggest_links(vault_root: str, note_path: str, limit: int = 5) -> list[dict]
~~~

Each suggestion has target, score, reasons, reciprocal, kind, and apply_operation. The scorer combines shared owner, shared project, explicit terms, existing MOC membership, target kind, and freshness. It rejects self-links, duplicate targets, unresolved targets, path traversal, and archived-only targets unless the reason is historical context.

When a note has at least 5 strong links, the module produces an MOC plan candidate instead of applying links. The plan is advisory and is converted to a Phase 1 link manifest only after user acceptance.

**TDD sequence**

1. Add tests for a strong reciprocal link, one-way link, duplicate suggestion, self-link, unresolved target, archived target, five-link MOC threshold, and idempotent rerun.
2. Run tests and confirm failure before implementation.
3. Implement deterministic scoring and reason generation.
4. Run focused tests and verify no file content changed.
5. Update the link skill with the proposal-review-accept-apply-verify sequence.

---

## Task 4: Detect freshness, supersession, and conflicts

**Files**

- Create C:/Users/11245/.claude/plugins/obsidian-suite/hooks/lib/freshness.py
- Create C:/Users/11245/.claude/plugins/obsidian-suite/tests/unit/test_freshness.py

**Interfaces**

~~~python
scan_freshness(
    vault_root: str,
    today: str,
    windows: tuple[int, int, int] = (30, 14, 3)
) -> dict
find_conflicts(vault_root: str) -> list[dict]
build_supersedes_plan(vault_root: str, source: str, target: str) -> dict
~~~

Freshness statuses are current, review, urgent, stale, timeless, invalid, or exempt. Dated decisions and plans use the policy valid_until field. Knowledge notes without a date remain timeless unless an owner or source explicitly marks them for review. Conflicts are detected from contradictory status, valid_until, or supersedes relations and returned with both paths and evidence reasons.

The build_supersedes_plan function returns a reversible metadata/link operation. It never changes status, moves a file, or removes an old note by itself.

**TDD sequence**

1. Add fixed-date tests for each freshness window, invalid date, timeless knowledge, exemption path, decision supersession, and conflict pair.
2. Run tests and observe the absent-module failure.
3. Implement date parsing and conflict detection with injected today values.
4. Verify the same vault snapshot produces the same result.

---

## Task 5: Build MOC and index plans without applying them

**Files**

- Create C:/Users/11245/.claude/plugins/obsidian-suite/hooks/lib/moc.py
- Create C:/Users/11245/.claude/plugins/obsidian-suite/tests/unit/test_moc.py

**Interfaces**

~~~python
build_moc_plan(vault_root: str, owner: str, threshold: int = 5) -> dict
build_index_plan(vault_root: str) -> dict
~~~

The build_moc_plan function groups canonical notes by owner and project, includes reciprocal links, excludes invalid and archived-only notes, and emits a proposed Markdown body plus transaction operations. It emits no plan when the owner has fewer than 5 canonical notes.

The build_index_plan function lists project and area MOCs, policy status, stale count, orphan count, and unresolved conflicts. It is idempotent: identical input snapshot and policy digest produce identical plan content and operation hashes.

**TDD sequence**

1. Add tests for the five-note threshold, four-note no-op, reciprocal backlinks, invalid target exclusion, archived history, and idempotent plan output.
2. Run tests before implementation and verify failure.
3. Implement plan builders that return data only.
4. Verify plans can be serialized into a Phase 1 manifest without changing the vault.

---

## Task 6: Integrate recall and maintenance hints into hooks

**Files**

- Modify C:/Users/11245/.claude/plugins/obsidian-suite/hooks/prompt-intent.py
- Modify C:/Users/11245/.claude/plugins/obsidian-suite/hooks/post-write-processor.py
- Modify C:/Users/11245/.claude/plugins/obsidian-suite/hooks/stop-report.py
- Modify C:/Users/11245/.claude/plugins/obsidian-suite/hooks/hooks.json
- Create C:/Users/11245/.claude/plugins/obsidian-suite/tests/hook/test_recall_hooks.py

**Required behavior**

- Prompt intent detects recall requests and attaches a query plus quadrant metadata to the event.
- A recall hint recommends INDEX or MOC reads before opening note bodies.
- Post-write emits link, freshness, and conflict counts for the changed note.
- Stop report includes canonical recall coverage, stale notes, orphan links, conflict pairs, and unapplied advisory plans.
- Hooks perform no implicit link insertion, move, archive, merge, or delete.
- Non-vault prompts and paths remain no-ops.

**TDD sequence**

1. Add event fixtures for recall prompts, ordinary prompts, capture writes, lifecycle manifests, and stop events.
2. Assert stable event keys: intent, quadrant, snapshot_digest, read_budget, canonical_count, advisory_count.
3. Run hook tests before implementation.
4. Implement integration with injected state and snapshot paths.
5. Run all unit and hook tests.

---

## Task 7: Create the recall benchmark and read-only real-vault audit

**Files**

- Create C:/Users/11245/.claude/plugins/obsidian-suite/tests/fixtures/recall_cases.json
- Create C:/Users/11245/.claude/plugins/obsidian-suite/tests/integration/test_recall_real_vault.py
- Extend C:/Users/11245/.claude/plugins/obsidian-suite/tests/helpers.py

**Benchmark contract**

Create 30–50 task cases spanning project recall, decision recall, related-note discovery, freshness review, conflict discovery, link suggestion, MOC planning, and missing-context handling. Each case defines prompt, context, expected quadrant, canonical paths, forbidden paths, and maximum read count.

The benchmark reports:

- Top-3 canonical accuracy at least 90 percent;
- link precision at least 85 percent;
- freshness detection at least 95 percent;
- zero forbidden-path reads;
- zero vault writes;
- deterministic snapshot digest and ranking order.

The real-vault audit uses OBSIDIAN_VAULT_PATH=D:/ObsidianWorkSpace/workspace when provided, reads at most the configured budget after index/MOC discovery, and stores no note content in logs.

**TDD sequence**

1. Add the fixture schema and count categories before implementing the benchmark.
2. Add temporary-vault tests with expected canonical paths.
3. Run the benchmark and confirm failures expose missing behavior rather than silently lowering thresholds.
4. Implement the audit and metric report.
5. Run the benchmark against the current vault in read-only mode.

---

## Task 8: Document the second-brain operating loop

**Files**

- Modify C:/Users/11245/.claude/plugins/obsidian-suite/README.md
- Modify C:/Users/11245/.claude/plugins/obsidian-suite/skills/writing/SKILL.md
- Modify C:/Users/11245/.claude/plugins/obsidian-suite/skills/lifecycle/SKILL.md
- Modify C:/Users/11245/.claude/plugins/obsidian-suite/skills/link/SKILL.md
- Modify C:/Users/11245/.claude/plugins/obsidian-suite/skills/recall/SKILL.md
- Create C:/Users/11245/.claude/plugins/obsidian-suite/tests/test_recall_docs_sync.py

**Required documentation statements**

- Recall starts with INDEX/MOC and returns canonical, related, freshness, conflicts, and gaps.
- Read budget is 3–8 notes and link suggestions are capped at 5.
- Ranking reasons and source layers are visible to the user.
- Link, MOC, supersedes, and freshness changes are advisory until accepted.
- Accepted changes use the governance manifest and capability gates.
- No automatic merge, archive, deletion, or reorder.
- Four-quadrant context controls when to ask, assume, augment, or experiment.
- Metrics and benchmark thresholds are part of release review.

**TDD sequence**

1. Add doc-sync tests for all required terms, paths, limits, and safety statements.
2. Run tests and confirm they fail before documentation changes.
3. Update the docs with one end-to-end recall example and one rejected-operation example.
4. Run doc-sync tests and the full suite.

## Exit gates

Phase 2 is ready for review only when:

- The recall packet shape is stable and documented.
- Top-3 canonical accuracy is at least 90 percent.
- Link precision is at least 85 percent.
- Freshness detection is at least 95 percent.
- Read budget and forbidden-path tests pass.
- No test changes the real vault.
- All advisory plans are manifest-compatible and unapplied by default.
- Hook events include quadrant and snapshot metadata.
- Documentation parity tests pass.
- git diff --check is clean and codegraph sync succeeds.

## Self-review checklist

- Every Phase 2 requirement in the approved design has a task, file owner, interface, and test command.
- Canonical retrieval is separated from related discovery and maintenance proposals.
- The link scorer is bounded, explainable, and idempotent.
- Freshness and conflict detection do not mutate notes.
- MOC threshold prevents navigation noise.
- The plan depends on, but does not duplicate, the governance kernel.
- No task contains an unresolved placeholder or an unbounded refactor.
