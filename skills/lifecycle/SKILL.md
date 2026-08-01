---
name: obsidian-suite:lifecycle
description: "笔记生命周期 hub：classify (PARA + OKM) + consolidate (合并/归档) + report (仪表盘). Bounded ops; no silent moves. Migrated from obsidian-classify + obsidian-consolidate + obsidian-report."
domain: PostToolUse:Write hook + Stop hook + user prompt
---

# obsidian-suite:lifecycle

**Hub routing.** Three bounded ops, each with a deterministic artifact
schema. The hub itself emits **no destructive move** — high-confidence
classify results emit a `lifecycle-move-proposal` artifact; the
operator approves before any file is touched.

| Op | Trigger | Output artifact | Side effects |
|---|---|---|---|
| `classify` | PostToolUse:Write (vault note) | `00-Inbox/processed/.lifecycle-move-proposal-*.md` (high confidence) **or** `00-Inbox/pending_review/<source>.md` (low confidence) | NONE on high-confidence (proposal only); NONE on low-confidence |
| `consolidate` | Stop hook (or "consolidate") | `00-Inbox/pending_review/.lifecycle-merge-plan-*.md` | NONE — merge plan only, no deletions |
| `report` | Stop hook (after consolidate) or "generate report" | `00-Inbox/processed/.lifecycle-report-*.md` | NONE — read-only aggregation |

**Stop gate** is **advisory** (`OSL-030` lives in
`hooks/stop_decision_coverage.py`); the real block on uncommitted
critical-path changes without a decision note is owned by that hook.

---

## §1 Op `classify`

### Trigger
- **PostToolUse:Write** hook (`OSL-001` reminder) — fires after
  `obsidian-suite:writing` writes a vault note and the frontmatter
  parses cleanly.
- User prompt: "classify this note" / "PARA placement".

### Inputs
- Frontmatter fields: `title`, `tags`, `summary`, `confidence`, `okm`,
  `created`, `valid_until`.
- Body: first 200 lines (the classifier never reads past the body
  excerpt — long bodies are streamed).

### Output artifact (high confidence, `confidence >= 0.7`)
Path: `00-Inbox/processed/.lifecycle-move-proposal-YYYY-MM-DD-<slug>.md`.

Frontmatter schema (locked):

```yaml
---
artifact: obsidian-suite
kind: lifecycle-move-proposal
target: 10-Projects/example.md
source: 00-Inbox/unprocessed/example.md
created: 2026-07-31
confidence: 0.82
rationale: "deadline-bound, scope < 1 month"
para: 10-Projects
okm: dated
---
```

Body: human-readable summary of the proposed move.

**The skill NEVER moves the source file.** The PreToolUse:Write guard
(`OSW-301..OSW-303`) blocks any direct write to the target path; the
operator must run the proposal through `obsidian-suite:writing` (which
issues a ticket-bound Create) for the move to actually happen.

### Output (low confidence, `confidence < 0.7`)
Path: `00-Inbox/pending_review/<source-basename>.md` — same shape as
the source, with an added `pending_review: true` field. **No move
artifact is emitted**; the source stays where it is until a human
reviews.

### Failure codes
- `OSL-101` — low-confidence without pending_review (the skill tried
  to silently drop a note). Hard fail; the artifact MUST land under
  `pending_review/` or the operator must approve manually.
- `OSL-102` — occupied target (target file already exists). The
  proposal is NOT emitted; the operator must resolve the conflict.

### Implementation surface
- `hooks/lib/lifecycle_prose.py::classify_op` — the classifier
  dispatcher; returns either a `MoveProposal` (high confidence) or
  the routing string `"pending_review:<source>"` (low confidence).
- `hooks/lib/lifecycle_prose.py::render_move_proposal` — render the
  proposal artifact.

---

## §2 Op `consolidate`

### Trigger
- **Stop hook** (after the lifecycle+link runs in the post-write
  pipeline complete).
- User prompt: "consolidate" / "merge notes" / "weekly cleanup".

### Inputs
- Whole-week scan of `00-Inbox/unprocessed/` and `30-Resources/`.
- Pending-review queue from the previous week.

### Output artifact
Path: `00-Inbox/pending_review/.lifecycle-merge-plan-YYYY-MM-DD.md`.

Frontmatter schema (locked):

```yaml
---
artifact: obsidian-suite
kind: lifecycle-merge-plan
created: 2026-07-31
sources:
  - 30-Resources/a.md
  - 30-Resources/b.md
target: 30-Resources/canonical.md
---
```

Body: per-source short rationale + decision criteria.

### Hard constraints
- **dry-run only.** The skill never deletes or moves source files.
- **Source preservation.** All sources listed in the plan remain
  in place until the operator executes each merge manually.
- **No cross-PARA moves without an explicit target.** The plan may
  propose cross-PARA moves, but the operator must approve each one.

### Failure codes
- `OSL-103` — source and target PARA mismatch without explicit
  override. (No implementation today — flagged for future hardening.)

### Implementation surface
- `hooks/lib/lifecycle_prose.py::consolidate_merge_plan` — builds the
  plan DTO.
- `hooks/lib/lifecycle_prose.py::render_merge_plan` — renders the
  artifact.

---

## §3 Op `report`

### Trigger
- **Stop hook** after `consolidate`.
- User prompt: "generate report" / "vault dashboard" / "weekly report".

### Inputs
- Counts derived from the vault:
  - `inbox` — file count under `00-Inbox/unprocessed/`.
  - `pending_review` — file count under `00-Inbox/pending_review/`.
  - `expired` — formal notes past `valid_until`.
  - `unresolved_decisions` — from
    `hooks.lib.critical_changes.unresolved_critical_changes`.
  - `link_gaps` — produced by `obsidian-suite:link`.

### Output artifact
Path: `00-Inbox/processed/.lifecycle-report-YYYY-MM-DD.md`.

Frontmatter schema (locked):

```yaml
---
artifact: obsidian-suite
kind: lifecycle-report
created: 2026-07-31
window: 7d
counts:
  inbox: 12
  pending_review: 3
  expired: 1
  unresolved_decisions: 2
  link_gaps: 4
---
```

Body: per-bucket callouts + a one-line trend.

### Hard constraints
- **Read-only.** The skill never edits vault notes from the report op.
- **No proactive push.** The report is rendered to a vault file;
  chat-side summary is opt-in via "show report summary".

### Failure codes
- (None currently — read-only path.)

### Implementation surface
- `hooks/lib/lifecycle_prose.py::report_aggregates` — counts.
- `hooks/lib/lifecycle_prose.py::render_report` — renders the
  artifact.
- `hooks/lib/lifecycle_prose.py::stop_advisory` — the advisory
  payload shape the Stop hook consumes for the clean-state summary.

---

## §4 Cross-cutting

### Determinism
- All artifacts render with stable YAML (sort_keys=False,
  allow_unicode=True); the same input produces the same byte output.
- The slug is `created.isoformat()` (YYYY-MM-DD).

### Bypass
- `OBSIDIAN_SUITE_STOP_BYPASS=1` disables the Stop hard block. The
  hub itself has no bypass; classify / consolidate / report all run
  to completion regardless of bypass state.

### Failure-code ownership
| Code | Owner |
|---|---|
| `OSL-001` | `hooks/post_write_lifecycle.py` (post-write reminder) |
| `OSL-010` | `hooks/post_edit_critical_rules.py` (post-edit reminder) |
| `OSL-020` | `hooks/pre_compact_decisions.py` (pre-compact hint) |
| `OSL-030` | `hooks/stop_decision_coverage.py` (Stop hard block) |
| `OSL-101` | this hub (low-confidence without pending_review) |
| `OSL-102` | this hub (occupied target) |

---

## §5 Anti-patterns (hard bans)

- ❌ **No silent moves.** A `lifecycle-move-proposal` is the only
  way a note can leave `00-Inbox/unprocessed/`; the proposal must be
  approved and routed through `obsidian-suite:writing`.
- ❌ **No silent drops.** Low-confidence notes MUST land under
  `pending_review/`. A note that fails to route is a bug.
- ❌ **No consolidation execution.** Consolidate emits a plan; the
  operator runs the plan.
- ❌ **No report-side edits.** The report op is read-only.