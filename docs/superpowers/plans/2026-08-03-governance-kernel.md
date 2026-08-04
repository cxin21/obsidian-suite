# Governance Kernel Implementation Plan

> For agentic workers: REQUIRED SUB-SKILL: Use superpowers:executing-plans to execute this plan task by task.

**Goal:** Make FILE-ROUTING-GUIDE.md and FILE-CONTENT-SPEC.md executable as one auditable governance kernel for the Obsidian vault, while preserving the current advisory default and preventing unapproved destructive maintenance.

**Architecture:** A versioned policy file is the machine-readable source for hard constraints. Pure Python validators and routers produce structured decisions. Every maintenance write is represented by a signed-by-content manifest, backed up, verified, and reversible. Markdown governance documents remain the human-readable source of rationale and examples; policy-sync tests detect drift.

**Tech Stack:** Python 3 standard library, unittest, JSON-compatible YAML, Markdown, existing Codex hook protocol. No new runtime dependency. The policy file is valid YAML and also valid JSON so the loader can use the standard library.

## Scope and non-goals

- Source repository: C:/Users/11245/.claude/plugins/obsidian-suite
- Target vault for read-only integration checks: D:/ObsidianWorkSpace/workspace
- Implement Phase 0 contract and Phase 1 governance kernel only.
- Do not implement autonomous merge, archive, delete, or reorder behavior.
- Do not write the real vault from unit or integration tests.
- Do not modify the Codex cache directly. Source changes are refreshed through the normal cachebuster and reinstall flow after review.
- Do not commit or push unless the user explicitly authorizes it.
- Preserve backwards compatibility for the current writing marker during the migration window, but do not let that marker authorize maintenance edits.

## Safety invariants

1. Advisory is the default mode. A warning may be emitted without changing a note.
2. Hard validation failures block a write before the tool call reaches the vault.
3. No operation can target a path outside the configured vault root.
4. No operation follows a symlink, junction, or other reparse point.
5. A maintenance operation requires an accepted manifest with a matching policy digest, capability, operation type, and exact target set.
6. Every applied manifest records pre-image and post-image SHA-256 values.
7. Rollback restores only the manifest's own backup and refuses on unexpected drift.
8. A bypass is never silent; it emits a structured event with reason, actor, target, and timestamp.
9. Four-quadrant context is event and manifest metadata, not note frontmatter.
10. Archive is preferred to deletion; this phase exposes only reversible archive plans.

## Test commands

Run all commands from C:/Users/11245/.claude/plugins/obsidian-suite.

~~~text
py -3 -X utf8 -m unittest discover -s tests -t .
py -3 -X utf8 -m unittest tests.unit.test_policy tests.unit.test_validator tests.unit.test_router
py -3 -X utf8 -m unittest tests.unit.test_transaction tests.hook.test_capability_scope
py -3 -X utf8 -m unittest tests.integration.test_real_vault_audit
git diff --check
codegraph sync
~~~

The real-vault test is read-only and skips when OBSIDIAN_VAULT_PATH is not set. The final verification uses OBSIDIAN_VAULT_PATH=D:/ObsidianWorkSpace/workspace.

---

## Task 1: Establish the policy contract and golden fixtures

**Files**

- Create C:/Users/11245/.claude/plugins/obsidian-suite/docs/vault-policy.yaml
- Create C:/Users/11245/.claude/plugins/obsidian-suite/tests/fixtures/policy_cases.json
- Create C:/Users/11245/.claude/plugins/obsidian-suite/tests/unit/test_policy.py

**Policy contract**

Use a top-level object with these exact keys:

~~~json
{
  "policy_version": 1,
  "source_documents": [
    "docs/FILE-ROUTING-GUIDE.md",
    "docs/FILE-CONTENT-SPEC.md"
  ],
  "frontmatter": {
    "required": ["okm", "title", "created", "tags", "status", "kind"],
    "okm": ["timeless", "dated", "pointer"],
    "status": ["draft", "active", "archived"],
    "kind": ["knowledge", "decision", "pointer", "plan"],
    "title_max_chars": 20,
    "tags_min": 3,
    "tags_max": 5,
    "archive_class": ["change", "evidence", "log", "plan"]
  },
  "routing": {
    "roots": ["00-Inbox", "10-Projects", "20-Areas", "30-Resources", "40-Archive"],
    "pending_review": "00-Inbox/pending_review",
    "archive": "40-Archive",
    "confidence_threshold": 0.7,
    "unknown_owner": "00-Inbox/pending_review"
  },
  "freshness": {
    "windows_days": [30, 14, 3],
    "dated_kinds": ["decision", "plan"],
    "requires_valid_until": true
  },
  "supersession": {
    "new_link_field": "supersedes",
    "old_link_field": "superseded_by",
    "archived_status": "archived"
  },
  "exceptions": {
    "paths": ["docs", "50-Daily", "90-MOCs", "99-Templates"],
    "operational_kinds": ["log", "report", "test-report", "index", "readme"]
  },
  "capabilities": {
    "writing": ["create_inbox"],
    "lifecycle": ["move", "archive", "supersede"],
    "link": ["add_backlink", "update_moc"],
    "rollback": ["restore_manifest"]
  }
}
~~~

The source document list and policy version are mandatory drift anchors. A policy loader must reject unknown top-level keys only when strict validation is requested; normal hook execution reports them as warnings so a future policy can be introduced safely.

**Golden fixture coverage**

Create exactly 30 named cases: 8 valid notes, 10 schema failures, 6 routing failures, and 6 lifecycle/link/freshness cases. Each case contains name, relative_path, content, expected_status, expected_errors, and quadrant. Include:

- Valid project, area, resource, docs exception, MOC exception, template exception, archive plan, and inbox capture.
- Missing required field including okm, invalid enum, title over 20 characters, tags below 3, tags above 5, invalid date, dated note without valid_until, pointer without a wikilink, operational kind outside an exception path, and malformed frontmatter.
- Unknown owner, confidence below 0.7, project note in an area path, plan outside 40-Archive/plans or .superpowers, path traversal, and archive note outside 40-Archive.
- Orphan link, stale dated note, supersedes without a resolvable target, conflict pair, duplicate canonical title, and an invalid backlink target.

**TDD sequence**

1. Write tests that load the fixture and assert all four category counts.
2. Write tests for valid policy loading, digest determinism, required keys, source document list, and strict policy validation.
3. Run the focused test command and confirm the tests fail because the policy loader does not exist.
4. Add the policy file and keep the tests executable without a third-party YAML package.
5. Run the focused test command and confirm the contract is green.

---

## Task 2: Implement policy loading, digest, and source synchronization

**Files**

- Create C:/Users/11245/.claude/plugins/obsidian-suite/hooks/lib/policy.py
- Extend C:/Users/11245/.claude/plugins/obsidian-suite/tests/unit/test_policy.py

**Interfaces**

~~~python
load_policy(vault_root: str) -> dict
policy_digest(policy: dict) -> str
validate_policy(policy: dict, strict: bool = True) -> list[str]
check_source_sync(vault_root: str, policy: dict) -> list[str]
~~~

The load_policy function resolves the policy relative to the plugin source, or uses an explicit OBSIDIAN_POLICY_PATH for isolated tests. It parses JSON-compatible YAML with the standard library and returns a deep-copied dictionary. It never reads credentials.

The policy_digest function canonicalizes keys, arrays, and booleans before hashing with SHA-256. The check_source_sync function verifies that every source document exists and that the policy version appears in the governance metadata block. It returns deterministic error strings rather than raising for ordinary policy mistakes.

**TDD sequence**

1. Add tests for missing policy, malformed JSON-compatible YAML, missing required key, wrong type, duplicate capability, digest stability, and source-document drift.
2. Run tests and observe failure on the missing module.
3. Implement the loader, strict validator, digest, and source check.
4. Run tests and assert errors include path-like field names so hook output is actionable.

---

## Task 3: Split validation from routing and preserve the guard adapter

**Files**

- Create C:/Users/11245/.claude/plugins/obsidian-suite/hooks/lib/validator.py
- Create C:/Users/11245/.claude/plugins/obsidian-suite/hooks/lib/router.py
- Modify C:/Users/11245/.claude/plugins/obsidian-suite/hooks/lib/guard.py
- Create C:/Users/11245/.claude/plugins/obsidian-suite/tests/unit/test_validator.py
- Create C:/Users/11245/.claude/plugins/obsidian-suite/tests/unit/test_router.py
- Extend C:/Users/11245/.claude/plugins/obsidian-suite/tests/unit/test_guard.py

**Interfaces**

~~~python
validate_note(path: str, content: str, policy: dict) -> dict
route_note(path: str, content: str, policy: dict) -> dict
~~~

Return values are stable dictionaries:

~~~python
{
  "hard_errors": [],
  "warnings": [],
  "exempt": False
}
~~~

~~~python
{
  "status": "route",
  "target": "10-Projects/example",
  "owner": "example",
  "confidence": 0.93,
  "reasons": ["explicit owner", "project path"],
  "quadrant": "共同已知"
}
~~~

The validator enforces frontmatter, okm, title length, created date, tag range, status, kind, valid_until for dated notes, pointer body wikilinks, archive_class values, supersedes and superseded_by links, archive path, plan path, operational exceptions, and path safety. The router only recommends a target; it never performs a move.

The guard.check_freshness function remains available with its existing tuple return shape and delegates to the new validator's freshness result. Existing callers must continue to pass their current unit tests.

**TDD sequence**

1. Convert the 30 policy fixture cases into validator and router assertions.
2. Add explicit tests for CRLF, UTF-8 Chinese titles, frontmatter delimiters, and a missing frontmatter block.
3. Run existing guard tests before changing guard.py to establish the compatibility baseline.
4. Implement pure functions with no filesystem writes.
5. Run focused and full tests.

---

## Task 4: Add reversible transaction manifests

**Files**

- Create C:/Users/11245/.claude/plugins/obsidian-suite/hooks/lib/transaction.py
- Create C:/Users/11245/.claude/plugins/obsidian-suite/tests/unit/test_transaction.py

**Interfaces**

~~~python
build_manifest(
    root: str,
    operations: list[dict],
    policy_version: int,
    quadrant: str,
    confidence: float
) -> dict
apply_manifest(root: str, manifest: dict, backup_root: str) -> dict
verify_manifest(root: str, manifest: dict) -> dict
rollback_manifest(root: str, backup_root: str) -> dict
~~~

Supported operation types are create, edit, move, and restore. Delete is not a supported operation. Each operation contains operation_id, type, source, target, expected_sha256, and content_sha256 when content is involved. The manifest contains manifest_id, created, policy_digest, quadrant, confidence, operations, preflight, and audit fields.

The build_manifest function canonicalizes and validates every path under root, rejects absolute paths and traversal, rejects reparse points, and records the expected source hash. The apply_manifest function creates a sibling backup directory, writes a manifest copy before mutation, applies operations in deterministic order, and records post-image hashes. The verify_manifest function checks paths and hashes. The rollback_manifest function refuses if the current post-image hash differs from the manifest and restores only the backup referenced by the manifest.

**TDD sequence**

1. Create a temporary vault fixture with nested notes and a symlink/junction test fixture where the platform permits it.
2. Write tests for create/edit/move/restore, exact SHA-256 records, deterministic operation order, path traversal, outside-root absolute paths, reparse points, source drift, failed verification, and successful rollback.
3. Run tests and confirm failure before implementation.
4. Implement atomic writes through a temporary sibling file followed by replace; keep the backup manifest append-only.
5. Run focused transaction tests and the complete suite.

---

## Task 5: Replace broad TTL authorization with capability-scoped markers

**Files**

- Modify C:/Users/11245/.claude/plugins/obsidian-suite/hooks/lib/state.py
- Modify C:/Users/11245/.claude/plugins/obsidian-suite/hooks/lib/mark.py
- Modify C:/Users/11245/.claude/plugins/obsidian-suite/hooks/pre-skill-marker.py
- Modify C:/Users/11245/.claude/plugins/obsidian-suite/hooks/pre-write-guard.py
- Create C:/Users/11245/.claude/plugins/obsidian-suite/tests/hook/test_capability_scope.py
- Extend C:/Users/11245/.claude/plugins/obsidian-suite/tests/unit/test_state.py

**Interfaces and command forms**

~~~python
drop_capability(
    capability: str,
    manifest_id: str | None = None,
    allowed_targets: list[str] | None = None
) -> dict
has_capability(capability: str, target: str, operation: str) -> bool
log_event(event: dict) -> None
log_bypass(reason: str, target: str, actor: str) -> None
~~~

~~~text
py -3 hooks/lib/mark.py drop --capability writing
py -3 hooks/lib/mark.py drop --capability lifecycle --manifest MANIFEST_ID
py -3 hooks/lib/mark.py drop --capability link --manifest MANIFEST_ID
py -3 hooks/lib/mark.py drop --capability rollback --manifest MANIFEST_ID
~~~

Writing capability authorizes one new capture in 00-Inbox and does not authorize editing an existing formal note. Lifecycle, link, and rollback capabilities require a manifest whose policy digest and target list match the proposed tool call. A marker expires only for the specific operation; there is no global time-to-live authorization.

**TDD sequence**

1. Add tests for writing create allowed, writing edit denied, lifecycle without manifest denied, accepted lifecycle target allowed, link target restriction, rollback target restriction, stale marker, forged manifest id, cross-vault target, and bypass event contents.
2. Run existing marker and guard hook tests to capture compatibility failures.
3. Implement capability records while preserving the existing capture marker file format as a read-only compatibility path.
4. Update hooks to resolve the requested tool operation and target before authorization.
5. Run all hook tests and inspect emitted JSON event lines.

---

## Task 6: Wire hard and advisory behavior into the hooks

**Files**

- Modify C:/Users/11245/.claude/plugins/obsidian-suite/hooks/pre-write-guard.py
- Modify C:/Users/11245/.claude/plugins/obsidian-suite/hooks/pre-skill-marker.py
- Modify C:/Users/11245/.claude/plugins/obsidian-suite/hooks/post-write-processor.py
- Modify C:/Users/11245/.claude/plugins/obsidian-suite/hooks/stop-report.py
- Modify C:/Users/11245/.claude/plugins/obsidian-suite/hooks/hooks.json
- Create C:/Users/11245/.claude/plugins/obsidian-suite/tests/hook/test_governance_flow.py

**Required behavior**

- Pre-write loads policy, validates the target, and returns a structured block or advisory result.
- A hard error blocks before a Write, Edit, or MultiEdit reaches the vault.
- A warning records a governance event and allows the operation only when the capability permits it.
- Post-write records policy digest, route decision, validator result, and quadrant metadata.
- Stop report summarizes blocked, warned, bypassed, and applied-manifest events without making changes.
- Hook JSON keeps current event names and adds explicit capability metadata; no implicit reorder or archive action is introduced.

**TDD sequence**

1. Add JSON fixture inputs for Write, Edit, MultiEdit, Skill, and Stop events.
2. Assert exact output keys: decision, reason_codes, policy_version, capability, target, and event_id.
3. Run hook tests before implementation and verify the old basic behavior remains available for capture.
4. Implement the flow with dependency injection for policy and state paths so tests use temporary directories.
5. Run all unit and hook tests.

---

## Task 7: Enforce documentation and policy parity

**Files**

- Modify C:/Users/11245/.claude/plugins/obsidian-suite/README.md
- Modify C:/Users/11245/.claude/plugins/obsidian-suite/skills/writing/SKILL.md
- Modify C:/Users/11245/.claude/plugins/obsidian-suite/skills/lifecycle/SKILL.md
- Modify C:/Users/11245/.claude/plugins/obsidian-suite/skills/link/SKILL.md
- Create C:/Users/11245/.claude/plugins/obsidian-suite/tests/test_policy_sync.py

**Required documentation statements**

- Policy location and policy version.
- okm enum and its cross-field rules.
- Hard constraints versus advisory suggestions.
- Four-quadrant metadata protocol.
- Capture, lifecycle, link, and rollback capability commands.
- Manifest, backup, verification, and rollback sequence.
- No direct maintenance writes and no delete operation.
- Source-of-truth relationship between the governance Markdown and policy file.
- Failure recovery and bypass logging.

**TDD sequence**

1. Write policy-sync tests that read the docs and assert the required paths, capability names, safety phrases, and policy version anchor.
2. Run the tests and confirm they fail on missing documentation statements.
3. Update the docs with concise operational instructions and examples.
4. Run policy-sync tests and then the full suite.

---

## Task 8: Add read-only real-vault audit and release gates

**Files**

- Create C:/Users/11245/.claude/plugins/obsidian-suite/tests/integration/test_real_vault_audit.py
- Extend C:/Users/11245/.claude/plugins/obsidian-suite/tests/helpers.py
- Create C:/Users/11245/.claude/plugins/obsidian-suite/tests/fixtures/real_vault_expected.json

**Audit behavior**

The audit discovers Markdown files under the configured vault root without writing, follows no reparse point, skips the plugin cache and hidden runtime state, and reports:

- routing status and owner coverage;
- hard validation failures;
- pending-review count;
- stale dated notes;
- orphan and unresolved wikilinks;
- policy-source drift;
- files that would be moved by an accepted manifest.

The expected fixture defines thresholds, not mutable note counts. The test fails if route accuracy is below 95 percent on the 30-case golden set, validator freshness coverage is below 95 percent, or any hard safety invariant is violated. It reports current-vault observations as data for review; it never edits, archives, or deletes notes.

**TDD sequence**

1. Add a skip-safe test when OBSIDIAN_VAULT_PATH is absent.
2. Add a temporary-vault integration test with a known fixture.
3. Run the test and verify no filesystem hash changes in the fixture.
4. Run against D:/ObsidianWorkSpace/workspace in read-only mode.
5. Run the complete suite, git diff --check, and codegraph sync.

## Exit gates

Phase 0/1 is ready for review only when all of these are true:

- The 30 golden policy cases are present and categorized exactly.
- Full unittest discovery is green.
- Route accuracy is at least 95 percent on the golden set.
- Freshness validation coverage is at least 95 percent.
- No hard safety invariant has a failing test.
- Transaction rollback passes with exact SHA-256 equality.
- Policy-sync tests pass.
- Real-vault audit makes no writes.
- git diff --check is clean.
- The source repository is clean except for intentional implementation files and the existing .codegraph/ index.

After review, refresh the Codex cache through the documented cachebuster and reinstall flow. Do not edit the cache in place.

## Self-review checklist

- Every Phase 0/1 requirement in the approved governance design has a task, file owner, interface, and test command.
- Every write-capable path has a capability and manifest gate.
- Destructive behavior is absent from the operation enum.
- The four quadrants are represented without polluting frontmatter.
- The real vault is read-only in tests.
- No task depends on a third-party package.
- No task contains an unresolved placeholder or an unbounded refactor.
