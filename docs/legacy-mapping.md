# Obsidian Suite Legacy Mapping

This document records every legacy component captured during the obsidian-suite full migration (commit baseline `f93bc42`).

## Component Mapping Table

| Legacy component | New location | Status | Parity evidence |
|---|---|---|---|
| `~/.claude/skills/obsidian-write/SKILL.md` | `skills/writing/SKILL.md` (rewritten) | migrated | `tests/scenario/test_writing_scenarios.py` 8 scenarios |
| `~/.claude/skills/obsidian-classify/SKILL.md` | folded into `skills/lifecycle/SKILL.md` (classify sub) | migrated | `tests/scenario/test_lifecycle_scenarios.py::test_classify_*` |
| `~/.claude/skills/obsidian-consolidate/SKILL.md` | folded into `skills/lifecycle/SKILL.md` (consolidate sub) | migrated | `tests/scenario/test_lifecycle_scenarios.py::test_consolidate_generates_merge_plan_only` |
| `~/.claude/skills/obsidian-link/SKILL.md` | `skills/link/SKILL.md` (rewritten) | migrated | `tests/scenario/test_link_scenarios.py` 8 scenarios |
| `~/.claude/skills/obsidian-report/SKILL.md` | folded into `skills/lifecycle/SKILL.md` (report sub) | migrated | `tests/scenario/test_lifecycle_scenarios.py::test_report_aggregates_*` |
| `~/.claude/hooks/pre-write-obsidian-skill-required.js` | `hooks/pre_write_guard.py` (rewritten, Python) | replaced | `tests/contract/test_pre_write_guard_contract.py` 20 contract tests; covers Write+Edit, ticket consume, fail-closed |
| `~/.claude/hooks/obsidian-pre-write-autocomplete-frontmatter.sh` | removed (frontmatter is mandatory and produced by the deterministic writer) | intentionally removed | `tests/unit/test_writer.py` asserts schema + writer builds frontmatter |
| `~/.claude/hooks/obsidian-post-write-trigger-classify.sh` | replaced by `hooks/post_write_lifecycle.py` | replaced | `tests/contract/test_post_write_lifecycle_contract.py` 5 scenarios |
| `~/.claude/hooks/obsidian-post-edit-remind-vault.sh` | replaced by `hooks/post_edit_critical_rules.py` | replaced | `tests/contract/test_post_edit_critical_rules_contract.py` |
| `~/.claude/hooks/obsidian-pre-compact-decision-dump.sh` | replaced by `hooks/pre_compact_decisions.py` | replaced | `tests/contract/test_pre_compact_decisions_contract.py` |
| `~/.claude/hooks/obsidian-stop-consolidate-report.sh` | replaced by `hooks/stop_decision_coverage.py` (with bypass env) | replaced | `tests/contract/test_stop_decision_coverage_contract.py` |
| `~/.claude/skills/obsidian-write/scripts/bootstrap.sh` | replaced by `hooks/lib/writer.py` (Python) | replaced | `tests/unit/test_writer.py` 13 named tests |
| Hidden `~/.claude/skills/.backup-obsidian-suite/` | retained untouched on disk | intentionally retained | n/a — kept as migration evidence |
| Duplicate local copies of the 5 official Obsidian skills under `~/.claude/skills/kepano-obsidian/` | reported; removal requires explicit user authorization | reported | n/a — out of scope by default |

## Behavioral Gaps (and rationale)

| Behavior | Migration status | Rationale |
|---|---|---|
| `okm:` was once auto-completed by `autocomplete-frontmatter` before guard denied | now mandatory and produced by writer | "Strict only Skill" policy per user decision |
| Legacy guard emitted STUB pass-through | replaced by ticket-bound deny/allow | spec §6 write authorization protocol |
| Legacy Stop hook blocked without bypass | now requires `OBSIDIAN_SUITE_STOP_BYPASS=1` to bypass | avoids accidental env-driven overrides |
| Pre-compact and Stop both only fired on global hooks.json change | now also fire on plugin `SKILL.md` change | matches plugin update workflow |

## Plugin Coverage

| Capability | Hook(s) | Skill |
|---|---|---|
| Strict formal-note Write | `pre_write_guard.py` (Write matcher) | `obsidian-suite:writing` |
| Strict formal-note Edit | `pre_write_guard.py` (Edit matcher) | `obsidian-suite:writing` |
| Post-write lifecycle context | `post_write_lifecycle.py` | `obsidian-suite:lifecycle`, `obsidian-suite:link` |
| Post-edit critical-path reminder | `post_edit_critical_rules.py` | n/a (advisory) |
| Pre-compact decision surfacing | `pre_compact_decisions.py` | n/a (advisory) |
| Stop decision coverage gate | `stop_decision_coverage.py` | n/a (gate) |