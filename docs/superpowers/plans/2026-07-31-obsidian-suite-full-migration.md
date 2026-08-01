# Obsidian Suite Full Migration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace all four Phase 1 STUB skills with a self-contained, strictly authorized, fully tested Obsidian lifecycle plugin and verify it against an isolated area of the real vault.

**Architecture:** Skills make semantic decisions; shared Python modules provide canonical paths, frontmatter schemas, one-time authorization tickets, and deterministic rendering. Claude Code hooks enforce strict formal-note writes and emit lifecycle events, while local-development loading and run-ID isolation make real-vault verification safe and repeatable.

**Tech Stack:** Python 3 on Windows 11 (`py -3` for hook commands), pytest, pytest-cov, PyYAML, Ruff, Black, Claude Code plugin hooks and Markdown skills.

## Global Constraints

- Formal vault Markdown creates and updates must be authorized exclusively by `obsidian-suite:writing`; forged metadata alone never authorizes a `Write` or `Edit`.
- Use canonical containment checks for Windows `\` and POSIX `/` paths; never use vault-name substring checks.
- Formal notes and machine artifacts use distinct schemas and distinct one-time ticket types.
- Do not modify existing business notes; real-vault tests operate only inside a unique run-ID directory and verify pre/post hashes.
- Do not read, copy, expose, rotate, or migrate credential values; record only the known risk.
- Do not edit plugin cache files as source.
- Any global Claude Code configuration change requires `Skill(update-config)` and an explicit user authorization pause.
- Any real-vault run, local marketplace override, legacy deletion, commit, push, or publication requires explicit user authorization.
- Hook commands use `py -3`; tests may use `sys.executable` for subprocess isolation.
- Executable Python coverage must be at least 80%; high-risk path and ticket modules target at least 95% branch coverage.
- Production modules should remain focused and below 400 lines; no file may exceed the global 800-line ceiling.

---

## 0. Phase Overview

| Phase | Theme | Independently mergeable? |
|---|---|---|
| **P0** | Test harness + fixture framework | Yes |
| **P1** | Shared canonical-path module | Yes |
| **P2** | Frontmatter/schema module | Yes |
| **P3** | Ticket store (state dir + atomic ops) | Yes |
| **P4** | Deterministic writer | Yes |
| **P5** | Strict PreToolUse guard (writes) | Yes |
| **P6** | PostToolUse Write/Edit hooks | Yes |
| **P7** | PreCompact + Stop hooks | Yes |
| **P8** | Skill 1: `writing` | Yes |
| **P9** | Skill 2: `lifecycle` | Yes |
| **P10** | Skill 3: `link` | Yes |
| **P11** | Skill 4: `kepano-tools` (hub) | Yes |
| **P12** | Local-dev loading + isolated real-vault harness | Yes |
| **P13** | Docs, legacy mapping, CI | Yes |
| **P14** | First-principles review + focused fixes | Yes |

Each phase closes with a **checkpoint** — a documented artifact (file or evidence log entry) that records the RED/GREEN/IMPROVE state and the next-phase authorization gate. **No phase auto-commits or auto-pushes;** checkpoints are evidence only.

---

## 1. Global Conventions (apply to every phase)

### 1.1 Repository layout after migration

```
C:/Users/11245/.claude/plugins/obsidian-suite/
├── .claude-plugin/
│   ├── plugin.json
│   └── marketplace.json
├── hooks/
│   ├── hooks.json
│   ├── pre_write_guard.py
│   ├── post_write_lifecycle.py
│   ├── post_edit_critical_rules.py
│   ├── pre_compact_decisions.py
│   ├── stop_decision_coverage.py
│   └── lib/
│       ├── canonical_path.py
│       ├── frontmatter.py
│       ├── ticket_store.py
│       ├── writer.py
│       ├── vault_root.py
│       └── diagnostics.py
├── skills/
│   ├── writing/SKILL.md
│   ├── lifecycle/SKILL.md
│   ├── link/SKILL.md
│   └── kepano-tools/SKILL.md
├── tests/
│   ├── conftest.py
│   ├── fixtures/
│   │   ├── hook_input/
│   │   │   ├── pre_write_guard_*.json
│   │   │   ├── post_write_lifecycle_*.json
│   │   │   ├── post_edit_critical_rules_*.json
│   │   │   ├── pre_compact_decisions_*.json
│   │   │   └── stop_decision_coverage_*.json
│   │   └── vault_layout/
│   ├── unit/
│   ├── contract/
│   ├── scenario/
│   └── isolated_vault/
├── docs/
│   ├── superpowers/specs/2026-07-31-obsidian-suite-full-migration-design.md
│   ├── legacy-mapping.md
│   ├── ci.md
│   ├── local-dev.md
│   └── run-id-hygiene.md
├── pyproject.toml
└── README.md
```

### 1.2 Dependency boundary

All hook scripts and the writer import a single shared module tree under `hooks/lib/`. Skills invoke the writer via `py -3 hooks/lib/writer.py` (or its `python -m` entry point if we add one); they never reimplement validation. Skills are pure prose — no executable code paths duplicate the writer.

### 1.3 TDD command template (every task)

```bash
# RED
py -3 -m pytest tests/unit/test_<module>.py::<Test>::<test_name> -x -q
# GREEN
py -3 -m pytest tests/unit/test_<module>.py::<Test>::<test_name> -x -q
# IMPROVE + verify suite
py -3 -m pytest --cov=hooks --cov-report=term-missing -q
```

Coverage target: **≥ 80 %** measured by `pytest --cov=hooks/lib --cov-report=term-missing`. Skill prose is not covered by `pytest-cov`; skill scenario tests cover semantic behavior.

### 1.4 Windows path discipline

All path comparisons go through `hooks/lib/canonical_path.py` — never raw substring. Tests must assert both `D:/...` and `D:\...` representations yield the same canonical form.

---

## 2. Phase P0 — Test Harness + Fixture Framework

**Goal:** pytest, coverage, hooks test scaffolding, and a deterministic fixture loader exist before any production module.

### Task P0.1 — `pyproject.toml` + test config

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/pyproject.toml`
- [ ] **Action:** declare `pytest>=8`, `pytest-cov`, `coverage[toml]`, `pyyaml`, `ruff`, `black` as dev deps; configure `pytest.ini_options` with markers (`unit`, `contract`, `scenario`, `isolated_vault`), `addopts = "--strict-markers --tb=short"`, `testpaths = ["tests"]`.
**Dependencies:** none.
**Risk:** Low — no executable behavior yet.

### Task P0.2 — `tests/conftest.py`

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/tests/conftest.py`
- [ ] **Action:** provide fixtures:

- `repo_root() -> Path` — absolute repo root.
- `fixtures_dir() -> Path` — `tests/fixtures`.
- `tmp_vault(tmp_path, request) -> Path` — isolated vault root; auto-cleanup at end of test.
- `isolated_run_id() -> str` — `os.urandom(8).hex()` per test, scoped to the function.
- `hook_stdin(request) -> dict` — loads `tests/fixtures/hook_input/<name>.json`.
- `purge_run_artifacts(vault: Path, run_id: str)` — recursive delete restricted to files matching `run_id` markers; refuses to delete anything outside `vault`.

**Dependencies:** P0.1.
**Risk:** Low.

### Task P0.3 — RED scaffold test

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/tests/unit/test_p0_smoke.py`

```python
def test_pytest_runs(repo_root):
    assert repo_root.exists()
```

RED command first fails (no `pytest` configured), then GREEN once `pyproject.toml` exists. Documents the TDD loop.

- [ ] **Checkpoint:** `docs/checkpoints/P0-harness.md` with `pytest --collect-only` output and installed dep list.

---

## 3. Phase P1 — Canonical Path Module

**Goal:** Single source of truth for path normalization, containment, and `.obsidian` classification.

### Task P1.1 — RED tests

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/tests/unit/test_canonical_path.py`

Required tests:

1. `test_normalize_forward_and_back_slashes_equivalent`
2. `test_windows_case_insensitive_compare`
3. `test_dot_segments_resolved`
4. `test_containment_resolves_parent_before_check`
5. `test_traversal_rejected` (`D:/Vault/../etc/passwd`)
6. `test_symlink_escape_rejected` (uses tmp symlink)
7. `test_obsidian_internal_dir_recognized` (`D:/Vault/.obsidian/foo.md` → category `internal`)
8. `test_artifact_prefix_not_whitelist_for_formal` — formal-note write to `D:/Vault/00-Inbox/processed/.link-suggestions-x.md` must be **rejected** as formal (no path-prefix shortcut).

### Task P1.2 — GREEN implementation

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/hooks/lib/canonical_path.py`
**Public surface:**

```python
from dataclasses import dataclass
from pathlib import Path, WindowsPath, PosixPath
from enum import Enum

class VaultCategory(Enum):
    NON_VAULT = "non_vault"
    VAULT_FORMAL = "vault_formal"
    VAULT_ARTIFACT = "vault_artifact"
    VAULT_INTERNAL = "vault_internal"

@dataclass(frozen=True)
class CanonicalPath:
    raw: str
    canonical: str  # forward-slash, lower-case on Windows

def normalize(path: str) -> CanonicalPath: ...
def configure_vault_root(absolute_root: Path) -> None: ...
def classify(canonical: CanonicalPath) -> VaultCategory: ...
def is_within(child: CanonicalPath, parent: CanonicalPath) -> bool: ...
def is_artifact_filename(filename: str) -> bool: ...
```

Internals:

- `os.path.normpath` + Windows-aware case folding via `str.casefold()`.
- `.obsidian` detection via `parts`, not substring.
- `.link-suggestions-*` and other artifact filenames matched with `fnmatch.fnmatch` on the filename component only.

**Dependencies:** P0 harness.
**Risk:** Medium — Windows symlink handling; covered by `tmp_path` symlink fixture.

### Task P1.3 — IMPROVE: deterministic coverage report

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/tests/unit/test_canonical_path_coverage.py`
Run `py -3 -m pytest --cov=hooks/lib/canonical_path --cov-report=term-missing tests/unit/test_canonical_path.py tests/unit/test_canonical_path_coverage.py`.
Target line + branch coverage ≥ 95 % for this module (highest-risk module).

- [ ] **Checkpoint:** `docs/checkpoints/P1-canonical-path.md` with coverage summary.

---

## 4. Phase P2 — Frontmatter / Schema Module

**Goal:** Parse only the leading YAML frontmatter block; reject body `okm:`; validate the formal-note and artifact schemas.

### Task P2.1 — RED tests

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/tests/unit/test_frontmatter.py`

1. `test_parses_leading_block_only`
2. `test_body_okm_is_not_metadata` — content `okm: dated` inside fenced code → invalid.
3. `test_formal_note_schema_required_fields`
4. `test_formal_note_schema_date_format_yyyy_mm_dd`
5. `test_valid_until_is_plus_90_days`
6. `test_artifact_schema_required_fields` (artifact/kind/target/created).
7. `test_yaml_special_characters_safe` — title `Quote: "x" & <y>` round-trips.
8. `test_chinese_title_unicode_safe`
9. `test_invalid_filename_chars_rejected` — `? * : < > |`.
10. `test_artifact_with_formal_ticket_rejected` (cross-type rejection — covered fully in P3/P4 but schema test only asserts `error.code == "OSW-002"`).

### Task P2.2 — GREEN implementation

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/hooks/lib/frontmatter.py`

```python
@dataclass(frozen=True)
class FormalNote:
    title: str
    created: date
    updated: date
    tags: tuple[str, ...]
    source: str
    status: Literal["draft", "active", "archived"]
    okm: Literal["dated", "timeless", "pointer"]
    valid_until: date
    confidence: Literal["low", "medium", "high"]
    written_by: str

@dataclass(frozen=True)
class Artifact:
    artifact: str
    kind: str
    target: str  # vault-relative POSIX path
    created: date

def parse_leading_frontmatter(content: str) -> dict[str, Any]: ...
def validate_formal(raw: dict[str, Any]) -> FormalNote: ...
def validate_artifact(raw: dict[str, Any]) -> Artifact: ...
def render_formal(note: FormalNote, body: str) -> str: ...
def render_artifact(artifact: Artifact, body: str) -> str: ...
```

Diagnostic codes:

- `OSW-001` invalid YAML at head
- `OSW-002` missing required field
- `OSW-003` field value out of set
- `OSW-004` body-only `okm:` detected
- `OSW-005` cross-type mismatch (artifact frontmatter on formal-note ticket, etc.)

**Dependencies:** P1.
**Risk:** Medium — `pyyaml.safe_load` is the parser; body-only detection uses bounded regex against lines after the closing `---`.

- [ ] **Checkpoint:** `docs/checkpoints/P2-frontmatter.md`.

---

## 5. Phase P3 — Ticket Store

**Goal:** Create, consume, and atomically invalidate short-lived authorization tickets bound to (target canonical path, content SHA-256, type, single-use).

### Task P3.1 — RED tests

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/tests/unit/test_ticket_store.py`

1. `test_issue_ticket_returns_id_and_path`
2. `test_consume_succeeds_once`
3. `test_consume_twice_raises_consumed`
4. `test_expired_ticket_raises_expired`
5. `test_path_mismatch_raises_path_mismatch`
6. `test_hash_mismatch_raises_hash_mismatch`
7. `test_formal_vs_artifact_ticket_not_interchangeable`
8. `test_state_dir_permissions_owner_only` (skipped on Windows where ACL API differs; mark `@pytest.mark.skip_on_windows_acl`).
9. `test_atomic_consume_under_concurrent_callers` — two threads racing on the same ticket; one wins, the other gets `Consumed`.

### Task P3.2 — GREEN implementation

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/hooks/lib/ticket_store.py`

```python
@dataclass(frozen=True)
class TicketRequest:
    canonical_target: CanonicalPath
    operation: Literal["create", "update"]
    content_sha256: str | None  # complete resulting content for create/full replacement
    source_sha256: str | None   # required for update
    patch_sha256: str | None    # hash of the exact Edit old/new patch for update
    kind: Literal["formal", "artifact"]
    ttl_seconds: int = 30

@dataclass(frozen=True)
class Ticket:
    id: str
    issued_at: datetime
    expires_at: datetime
    canonical_target: CanonicalPath
    content_sha256: str
    kind: Literal["formal", "artifact"]
    state_path: Path

class TicketError(Exception):
    code: Literal[
        "OSW-101",  # missing
        "OSW-102",  # expired
        "OSW-103",  # consumed
        "OSW-104",  # path mismatch
        "OSW-105",  # hash mismatch
        "OSW-106",  # kind mismatch
        "OSW-107",  # malformed
    ]

def configure(state_dir: Path) -> None: ...
def issue(req: TicketRequest) -> Ticket: ...
def consume(ticket_id: str, presented: TicketRequest) -> None: ...
```

Implementation notes:

- State directory defaults to `<plugin>/state/tickets/`; `configure()` overrides.
- Ticket file = `{id}.json` containing only metadata (no body).
- Atomic consume: write to `{id}.json.lock`, rename via `os.replace`, validate JSON, then `os.rename` to `{id}.consumed` and delete after a sync barrier.
- Permission tightening: `os.chmod(state_path, 0o600)`; on Windows, fall back to ACL via `icacls` only if explicitly requested by the test (otherwise skip).

**Dependencies:** P1, P2.
**Risk:** High — atomicity on Windows; concurrent test must be deterministic. Use `threading.Barrier` so both threads attempt `consume` simultaneously.

- [ ] **Checkpoint:** `docs/checkpoints/P3-ticket-store.md`.

---

## 6. Phase P4 — Deterministic Writer

**Goal:** Replace the legacy shell writer. Pure Python; produces normalized content, computes SHA-256, and issues a one-time ticket. Final formal write still goes through Claude Code `Write`.

### Task P4.1 — RED tests

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/tests/unit/test_writer.py`

1. `test_normalize_chinese_filename`
2. `test_normalize_invalid_filename_chars` (assert `OSW-201`)
3. `test_dry_run_does_not_write_files_or_persist_ticket`
4. `test_update_builds_exact_patch_without_touching_target`
5. `test_concurrent_source_hash_conflict_blocks_update`
6. `test_valid_until_default_is_plus_90_days`
7. `test_valid_until_override_with_iso_date`
8. `test_ticket_issued_with_correct_kind`
9. `test_formal_note_render_includes_required_frontmatter`
10. `test_artifact_render_includes_target_frontmatter`
11. `test_same_name_conflict_returns_path_uniqueness_error` (code `OSW-202`)
12. `test_windows_path_normalization_in_target`

### Task P4.2 — GREEN implementation

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/hooks/lib/writer.py`

```python
@dataclass(frozen=True)
class WriteRequest:
    title: str
    body: str
    tags: tuple[str, ...]
    source: str
    note_type: Literal["formal", "artifact"]
    destination_intent: Literal["inbox_unprocessed", "inbox_processed", "pending_review",
                                "resources", "areas", "projects", "archive", "explicit"]
    explicit_target: str | None = None
    valid_until: date | None = None
    artifact_kind: str | None = None
    artifact_target: str | None = None
    source_sha256: str | None = None  # for updates
    dry_run: bool = False

@dataclass(frozen=True)
class WriteResult:
    canonical_target: CanonicalPath
    content: str
    content_sha256: str
    ticket: Ticket
    dry_run: bool

def configure_writer(*, vault_root: Path, ticket_store_state: Path, clock: Callable[[], datetime] = utcnow) -> None: ...
def build(req: WriteRequest) -> WriteResult: ...
def render_markdown(req: WriteRequest) -> tuple[str, FormalNote | Artifact]: ...
```

Implementation notes:

- Filename = `YYYY-MM-DD-{slug}.md`. Slug = `unicodedata.normalize("NFKC", title).casefold()`, then `re.sub(r"[^a-z0-9\u4e00-\u9fff\-]+", "-", slug).strip("-")[:64]`.
- `dry_run=True` returns rendered content and ticket metadata without persisting a consumable ticket or touching the vault; tests assert that attempted consumption returns `OSW-101`.
- The writer never calls `os.replace` on a vault note. For updates it reads and hashes the current source, constructs the exact `Edit` patch, and issues an `operation="update"` ticket bound to `source_sha256` and `patch_sha256`; Claude Code performs the final `Edit` after the guard validates the unchanged source.
- `valid_until` default = `created + timedelta(days=90)`.

**Dependencies:** P1, P2, P3.
**Risk:** High — atomicity, content hash determinism, unicode normalization.

- [ ] **Checkpoint:** `docs/checkpoints/P4-writer.md`.

---

## 7. Phase P5 — Strict PreToolUse Guard

**Goal:** Replace `pre-write-guard.py` with a strict PreToolUse guard for both `Write` and `Edit`. Formal-note and artifact creation requires a matching create ticket; modification requires an update ticket bound to the current source hash and exact patch hash.

### Task P5.1 — RED contract tests

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/tests/contract/test_pre_write_guard_contract.py`

Fixtures live in `tests/fixtures/hook_input/pre_write_guard_*.json` (one per scenario):

| Fixture | Expected |
|---|---|
| `formal_with_valid_ticket.json` | allow create (echo stdin) |
| `formal_without_ticket.json` | deny `OSW-301` |
| `edit_with_valid_update_ticket.json` | allow update when source and patch hashes match |
| `edit_without_ticket.json` | deny `OSW-301` |
| `edit_source_changed.json` | deny `OSW-401` |
| `edit_patch_mismatch.json` | deny `OSW-402` |
| `formal_expired_ticket.json` | deny `OSW-102` |
| `formal_consumed_ticket.json` | deny `OSW-103` |
| `formal_hash_mismatch.json` | deny `OSW-105` |
| `artifact_with_formal_ticket.json` | deny `OSW-106` |
| `body_only_okm.json` | deny `OSW-004` |
| `non_vault_path.json` | allow |
| `obsidian_internal_path.json` | allow (internal category) |
| `path_traversal_attempt.json` | deny `OSW-302` |
| `malformed_non_vault_input.json` | exit 0 without interfering with a confirmed non-vault operation |
| `malformed_probable_vault_input.json` | deny `OSW-303` (fail closed) |
| `bypass_env_set.json` (env `OBSIDIAN_BYPASS_SKILL=1`) | allow |
| `windows_backslash_path.json` (target `D:\\Vault\\00-Inbox\\...`) | treated same as forward slash |
| `windows_case_difference.json` (`D:/vault/...` vs configured `D:/Vault/...`) | recognized as vault |

### Task P5.2 — GREEN implementation

- [ ] **Files:**

- `C:/Users/11245/.claude/plugins/obsidian-suite/hooks/pre_write_guard.py` (replaces `pre-write-guard.py` — the old name is removed only after the new script is verified; the hook command in `hooks.json` updates atomically).
- The new script imports `hooks.lib.canonical_path`, `hooks.lib.frontmatter`, `hooks.lib.ticket_store`.

Behavior summary (from spec §8):

| Condition | Result |
|---|---|
| Non-vault file | Allow (echo stdin) |
| `.obsidian` internal | Allow (separate category) |
| Vault formal note without valid ticket | Block `OSW-301` |
| Ticket expired/consumed/path-mismatched/hash-mismatched | Block (`OSW-102..106`) |
| Body-only `okm:` | Block `OSW-004` |
| Cross-type ticket (artifact vs formal) | Block `OSW-106` |
| Path traversal / symlink escape | Block `OSW-302` |
| `.obsidian` internal `.md` | Allow but categorized as `internal` |
| Unable to determine containment | Block `OSW-303` (diagnosis) |
| Hook error during a probable vault write | Exit 2 (fail closed) |
| Hook error on confirmed non-vault | Exit 0, echo stdin |

Diagnostic format (structured JSON to stdout):

```json
{
  "hookSpecificOutput": {
    "hookEventName": "PreToolUse",
    "permissionDecision": "deny|allow",
    "permissionDecisionReason": "<actionable message>",
    "diagnostic": {"code": "OSW-301", "vault_relative": "00-Inbox/unprocessed/x.md", "short_hash_prefix": "ab12"}
  }
}
```

**Dependencies:** P1, P2, P3.
**Risk:** High — JSON contracts; Windows path equivalence.

### Task P5.3 — `hooks/hooks.json` update

After the new script is verified, edit `hooks/hooks.json` so one PreToolUse entry matches `Write|Edit` and points to the new script. **Do not delete `pre-write-guard.py`** until both P13 and the local-dev load confirm parity; the legacy file becomes a documentation reference explaining the failure modes it exhibited.

- [ ] **Checkpoint:** `docs/checkpoints/P5-pre-write-guard.md` with `pytest tests/contract/test_pre_write_guard_contract.py -v` and `py -3 hooks/pre_write_guard.py < fixture.json` outputs.

---

## 8. Phase P6 — PostToolUse Write + Edit Hooks

**Goal:** After a successful formal-note write, emit classification + link-analysis context (machine-readable, not chat-visible). After `Edit` on critical rules or configuration, remind the user to also write a decision note.

### Task P6.1 — PostToolUse:Write

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/hooks/post_write_lifecycle.py`
**Inputs:** stdin JSON `{tool_name: "Write", tool_response: {success: true}, tool_input: {file_path, content}, ...}`.
**Behavior:** parses frontmatter; if formal note was written and ticket was consumed, emits a `hookSpecificOutput.additionalContext` JSON containing `{event: "post_write_lifecycle", note_path, ticket_id, frontmatter_summary, classification_invoked: true, link_invoked: true, diagnostic_code: "OSL-001"}`. Skill prose runs `obsidian-suite:lifecycle` and `obsidian-suite:link` in response — the hook itself does not classify.
**Risk:** Low — emission only.

### Task P6.2 — PostToolUse:Edit

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/hooks/post_edit_critical_rules.py`
**Behavior:** if `tool_input.file_path` matches a critical-path regex (`CLAUDE.md`, `hooks.json`, `MEMORY.md`, `*.obsidian-suite/**/SKILL.md`, etc.), emit `additionalContext` reminding the operator to create a decision note. Diagnostic `OSL-010`.
**Risk:** Low.

### Task P6.3 — RED contract tests

`tests/contract/test_post_write_lifecycle_contract.py` and `tests/contract/test_post_edit_critical_rules_contract.py` with fixtures:

- `post_write_lifecycle_success.json` → expect `additionalContext` present, no deny.
- `post_write_lifecycle_failure.json` (tool_response not success) → echo stdin.
- `post_edit_critical_rules_claudemd.json` → expect reminder.
- `post_edit_critical_rules_normal_file.json` → echo stdin.
- `post_edit_critical_rules_malformed.json` → exit 0, echo stdin.

### Task P6.4 — `hooks/hooks.json` registration

Add two entries; matcher `"Write"` for post-write, `"Edit"` for post-edit; `"command": "py -3 \"${CLAUDE_PLUGIN_ROOT}/hooks/<script>.py\""`; `timeout: 10`; `id: "obsidian-suite:post-write-lifecycle"` and `obsidian-suite:post-edit-critical-rules`.

**Dependencies:** P2 (frontmatter summary), P5 (ticket_id reuse).
**Risk:** Low.

- [ ] **Checkpoint:** `docs/checkpoints/P6-post-tool-use.md`.

---

## 9. Phase P7 — PreCompact + Stop Hooks

**Goal:** Surface important unsaved decisions before compaction; check decision coverage at session end and block only when the documented hard condition is met.

### Task P7.1 — PreCompact

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/hooks/pre_compact_decisions.py`
**Inputs:** stdin `{event: "PreCompact", session_id, transcript_path, ...}`.
**Behavior:** if the workspace contains changes to `CLAUDE.md`, `hooks.json`, `MEMORY.md`, or plugin `SKILL.md` files **without** a matching note under `00-Inbox/processed/decision-*.md` from the same day, emit `additionalContext` with the list and `diagnostic.code = "OSL-020"`. Exit 0 (advisory).
**Risk:** Low.

### Task P7.2 — Stop

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/hooks/stop_decision_coverage.py`
**Inputs:** stdin `{event: "Stop", session_id, ...}`.
**Behavior:** same change-detection as PreCompact. **Hard block condition**: a critical-path change without a decision note **AND** the operator has not set `OBSIDIAN_SUITE_STOP_BYPASS=1`. Block `OSL-030`. Non-block (advisory summary) otherwise.
**Risk:** Medium — incorrect blocking hurts workflow; covered by tests using isolated critical-change fixtures only (never real `settings.json`).

### Task P7.3 — RED contract tests

`tests/contract/test_pre_compact_decisions_contract.py` and `tests/contract/test_stop_decision_coverage_contract.py`:

- `pre_compact_with_pending_decisions.json` → advisory context, exit 0.
- `pre_compact_clean.json` → echo stdin, exit 0.
- `stop_with_missing_decision_and_no_bypass.json` → deny `OSL-030`.
- `stop_with_missing_decision_and_bypass.json` → echo stdin, exit 0.
- `stop_clean.json` → advisory summary, exit 0.

### Task P7.4 — `hooks/hooks.json` registration

Two entries; matcher omitted for `PreCompact` and `Stop`; command `py -3 "${CLAUDE_PLUGIN_ROOT}/hooks/<script>.py"`; `timeout: 10`.

**Dependencies:** P6 (shares change-detection helper).
**Risk:** Medium — Stop gating is a hard stop; we test it extensively with synthetic fixtures, never against real settings.

- [ ] **Checkpoint:** `docs/checkpoints/P7-pre-compact-stop.md`.

---

## 10. Phase P8 — Skill `obsidian-suite:writing`

**Goal:** Replace the Phase-1 STUB. Real skill prose that drives the writer and never calls `Write` directly without a ticket.

### Task P8.1 — RED scenario tests

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/tests/scenario/test_writing_scenarios.py`

Each scenario is a small harness that invokes the writer with the skill's prescribed inputs and asserts on the resulting `WriteResult`. (Skills are prose; we test the prose by replaying its example invocations through the writer.)

Scenarios:

1. `test_chinese_note_round_trip`
2. `test_yaml_special_title`
3. `test_same_name_conflict_keeps_existing`
4. `test_direct_write_bypass_blocked_by_guard` (integration with P5 fixture)
5. `test_forged_metadata_rejected` — payload that *looks* like formal but ticket is absent → `OSW-301`.
6. `test_ticket_replay_blocked` — issue → consume → second `Write` denied `OSW-103`.
7. `test_post_authorization_content_mutation_blocked` — content hash mismatch `OSW-105`.
8. `test_writing_emits_ticket_and_content_match` — writer output's SHA matches the consumed ticket's SHA.

### Task P8.2 — Skill prose

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/skills/writing/SKILL.md` (rewrite)

Frontmatter:

```yaml
---
name: writing
description: "Create and update formal Obsidian vault notes through deterministic rendering and one-time authorization. Use when the user says 记一下、写个、保存, or explicitly invokes obsidian-suite:writing. Do not use for claude-mem backfill."
---
```

Body sections:

1. **Inputs contract** — table of accepted parameters (title, body, tags, source, note_type, destination_intent, explicit_target, valid_until).
2. **Workflow** — call writer via `py -3 hooks/lib/writer.py build --json <req.json>`; verify `WriteResult.ticket`; call `Write` with `WriteResult.content` and `WriteResult.canonical_target`; expect `PreToolUse` to consume the ticket.
3. **Failure handling** — table of codes (OSW-301, OSW-302, OSW-303) and remediation.
4. **Examples** — three worked examples (Chinese note, YAML-special title, dry-run).
5. **Bypass** — only via `OBSIDIAN_BYPASS_SKILL=1` after explicit user authorization; record in decision note.

**Dependencies:** P4, P5.
**Risk:** Low (prose) — but verifies that the workflow described actually works end-to-end via the scenario tests.

- [ ] **Checkpoint:** `docs/checkpoints/P8-writing-skill.md` with the scenario output.

---

## 11. Phase P9 — Skill `obsidian-suite:lifecycle`

**Goal:** Routing skill with three bounded operations: `classify`, `consolidate`, `report`. No silent moves.

### Task P9.1 — RED scenario tests

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/tests/scenario/test_lifecycle_scenarios.py`

1. `test_classify_high_confidence_produces_move_proposal` — proposal artifact only, no move executed.
2. `test_classify_low_confidence_routes_to_pending_review`.
3. `test_classify_occupied_target_blocked` (source-hash unchanged, target exists).
4. `test_consolidate_generates_merge_plan_only` — no deletions.
5. `test_stop_with_missing_decision_blocks` (integration with P7).
6. `test_stop_clean_emits_advisory_summary`.
7. `test_report_aggregates_inbox_pending_review_expired_unresolved_decisions_link_gaps`.
8. `test_classify_proposal_records_rationale_and_confidence`.

### Task P9.2 — Skill prose + minimal logic

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/skills/lifecycle/SKILL.md` (rewrite)

Three sub-sections, each with:

- **Trigger** (which hook or prompt invokes it).
- **Inputs** (frontmatter fields consumed; max body lines read).
- **Output artifact** (path, frontmatter schema, body schema).
- **Failure codes** (`OSL-101` low-confidence without pending_review, `OSL-102` occupied target, etc.).

Move proposal artifact frontmatter:

```yaml
---
artifact: obsidian-suite
kind: lifecycle-move-proposal
target: 10-Projects/example.md
source: 00-Inbox/unprocessed/example.md
created: 2026-07-31
confidence: 0.82
rationale: "deadline-bound, scope < 1 month"
---
```

Merge plan artifact frontmatter:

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

Report artifact frontmatter:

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

**Dependencies:** P2, P6.
**Risk:** Medium — semantic decisions stay in prose; tests verify that proposals always carry rationale + confidence and that no destructive move happens without explicit operator approval.

- [ ] **Checkpoint:** `docs/checkpoints/P9-lifecycle-skill.md`.

---

## 12. Phase P10 — Skill `obsidian-suite:link`

**Goal:** Ranked candidate suggestions with rationale and confidence. Writes an artifact; never edits the target by default.

### Task P10.1 — RED scenario tests

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/tests/scenario/test_link_scenarios.py`

1. `test_clear_related_notes_returns_ranked_candidates_with_rationale`.
2. `test_same_name_different_meaning_excluded`.
3. `test_existing_links_excluded_from_suggestions`.
4. `test_no_candidates_emits_empty_artifact_with_explanation`.
5. `test_target_body_unchanged_after_link_run` — snapshot hash before/after.
6. `test_target_bound_artifact_path_used`.
7. `test_confirmed_insertion_uses_controlled_update_with_source_hash_check` — change `source_sha256` mid-flight → `OSW-401`.
8. `test_link_artifact_writes_use_artifact_ticket_only`.

### Task P10.2 — Skill prose

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/skills/link/SKILL.md` (rewrite)

Sections:

- **Trigger** (PostToolUse:Write + classify complete).
- **Inputs** (`title`, `tags`, `summary`, max 200 body lines).
- **Output artifact** `00-Inbox/processed/.link-suggestions-YYYY-MM-DD.md` with frontmatter `kind: link-suggestions`.
- **Confirmation flow** — controlled update requires source SHA match (`OSW-401` on mismatch).
- **Failure codes** (`OSK-101` no candidates + explanation required, `OSK-102` source-hash mismatch, etc.).

**Dependencies:** P2, P6.
**Risk:** Medium — body snapshot comparison must not be flaky.

- [ ] **Checkpoint:** `docs/checkpoints/P10-link-skill.md`.

---

## 13. Phase P11 — Skill `obsidian-suite:kepano-tools`

**Goal:** Pure routing hub. No logic duplication. Verifiable routing table.

### Task P11.1 — RED scenario tests

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/tests/scenario/test_kepano_tools_scenarios.py`

1. `test_route_table_complete` — five entries, one per kepano tool.
2. `test_no_duplicate_implementation_files` — repo must not contain `hooks/lib/defuddle*`, `hooks/lib/json_canvas*`, etc.
3. `test_routes_emit_skill_invocation_block` — skill produces an instruction to invoke `obsidian:defuddle` (etc.) rather than executing the tool.
4. `test_ambiguous_input_prompts_user`.
5. `test_unknown_intent_falls_through_with_diagnostic`.

### Task P11.2 — Skill prose

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/skills/kepano-tools/SKILL.md` (rewrite)

Add explicit:

- **No-implementation clause** — the hub contains zero executable logic that overlaps with the five downstream skills.
- **Routing matrix** — five rows, each naming the underlying `obsidian:` skill and a sample trigger phrase.
- **Failure codes** (`OSK-201` ambiguous, `OSK-202` unknown).

**Dependencies:** None beyond the plugin file structure.
**Risk:** Low.

- [ ] **Checkpoint:** `docs/checkpoints/P11-kepano-tools.md`.

---

## 14. Phase P12 — Local Dev Loading + Isolated Real-Vault Harness

**Goal:** Make the plugin loadable from source for edit-test cycles. Provide a run-id-scoped harness that exercises the system against a real vault area without polluting business notes.

### Task P12.1 — Local development load

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/docs/local-dev.md`

Contents:

- How to register the plugin source via a `marketplace.json` in `~/.claude/plugins/marketplace-cache/` pointing to the local path.
- How to confirm the loaded version: read `cache/<plugin>/<version>/plugin.json` after a clean restart, and compare `version` + `description` to the source.
- How to avoid editing `cache/` directly: **warning** that cache edits are overwritten by updates (consistent with `plugin-cache-edits-overwritten` MEMORY).
- Bypass only via `OBSIDIAN_BYPASS_SKILL=1` after explicit user authorization.

### Task P12.2 — Isolated real-vault harness

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/tests/isolated_vault/test_runtime_smoke.py`

The harness uses a unique run ID (`RUN_ID = os.urandom(8).hex()`), under `D:/ObsidianWorkSpace/workspace/.superpowers/obsidian-suite-runs/<RUN_ID>/`. Steps:

1. Confirm loaded version matches source via `cache/.../plugin.json` read.
2. Verify direct formal-note `Write` is rejected by the real guard (`OSW-301`).
3. Verify `obsidian-suite:writing` authorizes and creates a formal note.
4. Verify `PostToolUse` lifecycle context appears.
5. Exercise `classify` → verify proposal/pending-review artifact.
6. Exercise `link` → verify suggestion artifact.
7. Exercise `consolidate` + `report` → verify artifacts.
8. Test `Stop` gate against isolated critical-change fixtures only; never against production `settings.json`.
9. Restart Claude Code (or reload plugin) and repeat smoke test.
10. Remove only run-owned artifacts (`<RUN_ID>` marker in filename or directory name). **Snapshot business notes before and after**; assert no business note hash changed.

**Risk:** High — touches the real vault. **Halt and request user authorization** before invoking this phase in a real run.

**Dependencies:** P5..P11.
**Risk:** High — must not modify business notes.

- [ ] **Checkpoint:** `docs/checkpoints/P12-isolated-real-vault.md` with pre/post snapshot hashes.

---

## 15. Phase P13 — Docs / Legacy Mapping / CI

### Task P13.1 — Legacy mapping document

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/docs/legacy-mapping.md`

Per spec §9:

| Legacy component | New location | Status |
|---|---|---|
| `~/.claude/skills/obsidian-write/SKILL.md` | `skills/writing/SKILL.md` (rewritten) | migrated |
| `~/.claude/skills/obsidian-classify/SKILL.md` | folded into `skills/lifecycle/SKILL.md` (classify sub) | migrated |
| `~/.claude/skills/obsidian-consolidate/SKILL.md` | folded into `skills/lifecycle/SKILL.md` (consolidate sub) | migrated |
| `~/.claude/skills/obsidian-link/SKILL.md` | `skills/link/SKILL.md` (rewritten) | migrated |
| `~/.claude/skills/obsidian-report/SKILL.md` | folded into `skills/lifecycle/SKILL.md` (report sub) | migrated |
| `~/.claude/hooks/pre-write-obsidian-skill-required.js` | `hooks/pre_write_guard.py` (rewritten) | replaced |
| `~/.claude/skills/obsidian-write/scripts/bootstrap.sh` | `hooks/lib/writer.py` + `tests/unit/test_writer.py` | replaced |
| Hidden `.backup-obsidian-suite/` | retained untouched | intentionally retained |
| Duplicate local copies of the 5 official Obsidian skills | reported; removal only via approved cleanup | reported |

Each row records:

- exact path evidence;
- parity tests covering the migration;
- any behavior gap (with rationale).

### Task P13.2 — CI documentation + workflow

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/docs/ci.md` + `.github/workflows/test.yml`

`docs/ci.md` documents the four commands run by CI:

```bash
py -3 -m ruff check hooks tests
py -3 -m black --check hooks tests
py -3 -m pytest --cov=hooks/lib --cov-report=term --cov-fail-under=80 -q
py -3 -m pytest tests/contract -q   # hook stdin/stdout contracts
```

`.github/workflows/test.yml` (Windows + Linux matrix) runs the four commands on push. **No auto-publish;** the publish step is documented but commented out and requires explicit human action.

### Task P13.3 — Run-id-hygiene doc

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/docs/run-id-hygiene.md`

Explains:

- Every isolated-vault test must include `<RUN_ID>` in every path it creates.
- A single `purge_run_artifacts(run_id)` helper removes only matching files; refuses to delete anything outside the run directory.
- Pre/post business-note snapshot hashes are mandatory.

### Task P13.4 — Credential-risk note

- [ ] **File:** `C:/Users/11245/.claude/plugins/obsidian-suite/docs/credential-risk.md`

Documents that the known plaintext credential in the global settings file is **outside this scope** per the user decision. The plugin does not read, expose, or modify those values. No diagnostic code references them.

**Dependencies:** all earlier phases.
**Risk:** Low.

- [ ] **Checkpoint:** `docs/checkpoints/P13-docs-ci.md`.

---

## 16. Phase P14 — First-Principles Review + Focused Fixes

**Goal:** Final whole-branch review of the migration, fixing only what is required by the acceptance criteria.

### Task P14.1 — Review checklist

- None of the four skills reports STUB status.
- Every legacy behavior has an explicit migrated/replaced/retired mapping.
- Required lifecycle hooks are registered inside the plugin.
- No registered hook points to a missing script.
- Windows path tests pass.
- An unauthorized real formal-note write is demonstrably blocked.
- An authorized writing-skill write succeeds in the isolated real vault area.
- Lifecycle, link, and artifact flows succeed end to end.
- All unit and contract tests pass.
- Executable Python coverage ≥ 80 %.
- Local dev load and post-reload smoke tests pass.
- No existing business note modified.
- Known plaintext credentials are reported without reading, exposing, or changing their values.
- No commit, push, or publication occurs without explicit user authorization.

### Task P14.2 — Fix loop

For each review finding: RED test → GREEN implementation → IMPROVE → re-run the full suite. Each fix becomes its own checkpoint entry.

**Dependencies:** All earlier phases.
**Risk:** Low.

- [ ] **Checkpoint:** `docs/checkpoints/P14-final-review.md` with the checklist marked complete and the `pytest` final output.

---

## 17. Cross-Phase Quality Gates

Every phase closes with the following mandatory checks before moving to the next phase:

```bash
py -3 -m pytest tests/unit -q                       # module tests pass
py -3 -m pytest tests/contract -q                   # hook stdin/stdout contracts pass
py -3 -m pytest --cov=hooks/lib --cov-fail-under=80 # coverage threshold met
py -3 -m ruff check hooks tests                     # lint clean
py -3 -m black --check hooks tests                  # format clean
git -C "$REPO" status --porcelain                   # no untracked artifacts inside the plugin tree (sanity)
```

If `git status` reports modifications inside `~/.claude/` (the plugin runtime cache or anything else outside the plugin repo), the operator is alerted and asked to confirm before continuing.

---

## 18. Authorization Gates (hard pauses)

The plan pauses and surfaces a request for explicit user authorization at each of the following decision points:

| Trigger | Required authorization |
|---|---|
| Switching `hooks/hooks.json` PreToolUse command to the new `pre_write_guard.py` (P5.3) | confirm swap is wanted |
| Loading the plugin from local source (P12.1) | confirm the marketplace override |
| Running the isolated real-vault harness (P12.2) | confirm the vault area and run-id policy |
| Any edit to global `~/.claude/settings.json` or `~/.claude/hooks.json` | **must use `Skill(update-config)`**; confirm change |
| Any removal of legacy backup files (`.backup-obsidian-suite/` or duplicate `obsidian-*` skill copies) | confirm; out-of-scope by default |
| **Any `git commit`, `git push`, or plugin publish** | confirm explicitly; never auto |

At each pause, the chat surfaces:

- what the next step will do,
- what files it will touch,
- which acceptance criterion it advances,
- what evidence will be produced.

---

## 19. Final Acceptance Evidence Bundle

After P14 the following artifacts must exist:

- `docs/checkpoints/P0-harness.md` ... `P14-final-review.md` (one per phase).
- `docs/legacy-mapping.md` — every legacy component mapped.
- `docs/ci.md` — CI commands documented.
- `docs/local-dev.md` — local-dev load procedure.
- `docs/run-id-hygiene.md` — cleanup rules.
- `docs/credential-risk.md` — scope exclusion note.
- `tests/unit`, `tests/contract`, `tests/scenario`, `tests/isolated_vault` — all green.
- Coverage report (terminal text + `coverage.xml`) showing ≥ 80 %.
- Pre/post business-note snapshot hashes for the isolated-vault harness.

---

## 20. Sample Test Code (key fixtures)

### 20.1 PreToolUse guard contract — vault-formal with valid ticket

`C:/Users/11245/.claude/plugins/obsidian-suite/tests/fixtures/hook_input/pre_write_guard_formal_with_valid_ticket.json`:

```json
{
  "tool_name": "Write",
  "tool_input": {
    "file_path": "D:/ObsidianWorkSpace/workspace/00-Inbox/unprocessed/2026-07-31-test.md",
    "content": "---\ntitle: Test\ncreated: 2026-07-31\nupdated: 2026-07-31\ntags: [t]\nsource: conversation\nstatus: draft\nokm: dated\nvalid_until: 2026-10-29\nconfidence: medium\nwritten_by: obsidian-suite:writing\n---\n\nbody"
  },
  "obsidian_suite": {
    "ticket_id": "T-20260731-abcd1234",
    "presented_sha256": "<sha-of-content-above>"
  }
}
```

`C:/Users/11245/.claude/plugins/obsidian-suite/tests/contract/test_pre_write_guard_contract.py`:

```python
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
HOOK = REPO / "hooks" / "pre_write_guard.py"
FIXTURES = REPO / "tests" / "fixtures" / "hook_input"


def _run_hook(fixture_name: str, env: dict[str, str] | None = None) -> dict:
    payload = (FIXTURES / fixture_name).read_text(encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(HOOK)],
        input=payload,
        capture_output=True,
        text=True,
        env=env,
        timeout=15,
    )
    assert proc.returncode in (0, 2), proc.stderr
    return json.loads(proc.stdout or "{}")


@pytest.mark.contract
def test_formal_with_valid_ticket_is_allowed():
    out = _run_hook("pre_write_guard_formal_with_valid_ticket.json")
    assert "hookSpecificOutput" not in out or out["hookSpecificOutput"]["permissionDecision"] != "deny"


@pytest.mark.contract
def test_formal_without_ticket_is_denied():
    out = _run_hook("pre_write_guard_formal_without_ticket.json")
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert out["hookSpecificOutput"]["diagnostic"]["code"] == "OSW-301"


@pytest.mark.contract
def test_body_only_okm_is_denied():
    out = _run_hook("pre_write_guard_body_only_okm.json")
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert out["hookSpecificOutput"]["diagnostic"]["code"] == "OSW-004"


@pytest.mark.contract
def test_non_vault_path_is_allowed():
    out = _run_hook("pre_write_guard_non_vault_path.json")
    assert "hookSpecificOutput" not in out


@pytest.mark.contract
def test_windows_backslash_path_treated_as_vault():
    out = _run_hook("pre_write_guard_windows_backslash_path.json")
    # Body lacks frontmatter; must be denied as vault formal write.
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"


@pytest.mark.contract
def test_malformed_probable_vault_input_fails_closed():
    out = _run_hook("pre_write_guard_malformed_probable_vault_input.json")
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert out["hookSpecificOutput"]["diagnostic"]["code"] == "OSW-303"
```

### 20.2 Ticket store — consume-twice

`C:/Users/11245/.claude/plugins/obsidian-suite/tests/unit/test_ticket_store.py`:

```python
import pytest
from hooks.lib import ticket_store
from hooks.lib.ticket_store import (
    TicketError, TicketRequest, configure, consume, issue,
)


@pytest.mark.unit
def test_consume_succeeds_once(tmp_path):
    configure(tmp_path / "tickets")
    req = TicketRequest(
        canonical_target="D:/Vault/00-Inbox/unprocessed/x.md",
        operation="create",
        content_sha256="a" * 64,
        source_sha256=None,
        patch_sha256=None,
        kind="formal",
    )
    t = issue(req)
    consume(t.id, req)
    with pytest.raises(TicketError) as exc:
        consume(t.id, req)
    assert exc.value.code == "OSW-103"


@pytest.mark.unit
def test_hash_mismatch_blocks_consume(tmp_path):
    configure(tmp_path / "tickets")
    req = TicketRequest(
        canonical_target="D:/Vault/00-Inbox/unprocessed/x.md",
        operation="create",
        content_sha256="a" * 64,
        source_sha256=None,
        patch_sha256=None,
        kind="formal",
    )
    t = issue(req)
    with pytest.raises(TicketError) as exc:
        consume(t.id, TicketRequest(**{**req.__dict__, "content_sha256": "b" * 64}))
    assert exc.value.code == "OSW-105"


@pytest.mark.unit
def test_formal_and_artifact_tickets_not_interchangeable(tmp_path):
    configure(tmp_path / "tickets")
    formal = issue(TicketRequest(
        canonical_target="D:/Vault/00-Inbox/unprocessed/x.md",
        operation="create",
        content_sha256="c" * 64,
        source_sha256=None,
        patch_sha256=None,
        kind="formal",
    ))
    with pytest.raises(TicketError) as exc:
        consume(formal.id, TicketRequest(**{**formal.__dict__, "kind": "artifact"}))
    assert exc.value.code == "OSW-106"
```

### 20.3 Writer — formal note round trip

`C:/Users/11245/.claude/plugins/obsidian-suite/tests/unit/test_writer.py`:

```python
import hashlib
from datetime import date

import pytest
from hooks.lib import writer
from hooks.lib.writer import WriteRequest, build, configure_writer


@pytest.mark.unit
def test_formal_note_render_includes_required_frontmatter(tmp_path):
    configure_writer(vault_root=tmp_path, ticket_store_state=tmp_path / "tickets")
    req = WriteRequest(
        title="测试中文标题",
        body="body",
        tags=("t",),
        source="conversation",
        note_type="formal",
        destination_intent="inbox_unprocessed",
    )
    result = build(req)
    assert "okm: dated" in result.content
    assert "title: 测试中文标题" in result.content
    assert "valid_until: 2026-10-29" in result.content
    expected_sha = hashlib.sha256(result.content.encode("utf-8")).hexdigest()
    assert result.content_sha256 == expected_sha
    assert result.ticket.content_sha256 == expected_sha
```

### 20.4 Stop gate — isolated critical change fixture

`C:/Users/11245/.claude/plugins/obsidian-suite/tests/contract/test_stop_decision_coverage_contract.py`:

```python
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
HOOK = REPO / "hooks" / "stop_decision_coverage.py"
FIXTURES = REPO / "tests" / "fixtures" / "hook_input"


def _run(payload: dict) -> dict:
    proc = subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode in (0, 2), proc.stderr
    return json.loads(proc.stdout or "{}")


@pytest.mark.contract
def test_stop_blocks_when_decision_note_missing_and_no_bypass():
    payload = json.loads((FIXTURES / "stop_with_missing_decision_and_no_bypass.json").read_text())
    out = _run(payload)
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert out["hookSpecificOutput"]["diagnostic"]["code"] == "OSL-030"
```

### 20.5 Isolated real-vault harness skeleton

`C:/Users/11245/.claude/plugins/obsidian-suite/tests/isolated_vault/test_runtime_smoke.py`:

```python
import os
import shutil
from pathlib import Path

import pytest

VAULT_ROOT = Path("D:/ObsidianWorkSpace/workspace")
RUN_ROOT = VAULT_ROOT / ".superpowers" / "obsidian-suite-runs"
RUN_ID = os.urandom(8).hex()


@pytest.fixture(scope="module")
def run_dir():
    d = RUN_ROOT / RUN_ID
    d.mkdir(parents=True, exist_ok=True)
    yield d
    # Cleanup is restricted to this directory; refuses to operate outside.
    for child in d.iterdir():
        if child.is_dir():
            shutil.rmtree(child)
        else:
            child.unlink()


def test_direct_write_blocked_by_real_guard(run_dir):
    # Invoke the live PreToolUse hook (the loaded plugin instance) via
    # `py -3 hooks/pre_write_guard.py` against a synthetic stdin payload
    # targeting run_dir/<RUN_ID>/direct-attempt.md.
    target = run_dir / f"{RUN_ID}-direct-attempt.md"
    payload = {
        "tool_name": "Write",
        "tool_input": {"file_path": str(target), "content": "no frontmatter"},
    }
    # The test asserts that the guard denies; details depend on the
    # loaded plugin's PreToolUse registration.
```

---

## 21. Coverage Strategy and Threshold Enforcement

- **Threshold**: `--cov-fail-under=80` enforced in CI and in the local quality-gate block.
- **Modules expected to exceed 90 %**: `canonical_path.py`, `frontmatter.py`, `ticket_store.py`, `writer.py`, all five hook scripts.
- **Modules exempted from coverage**: `__init__.py`, `_version.py`.
- **Reports**: terminal summary + `coverage.xml` artifact uploaded by CI for diff-tracking.
- **Branch coverage**: enabled with `branch = true` in `pyproject.toml`'s `[tool.coverage.run]` and `[tool.coverage.report]` sections; missing branches fail CI.

---

## 22. Risk Register (cross-phase)

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Windows path edge cases slip past `canonical_path` | Medium | High | P1 RED includes forward/back slash, case, traversal, symlink, and case-difference fixtures; branch coverage ≥ 95 % |
| Stop hook blocks legitimate sessions | Medium | High | P7 RED covers clean + bypass cases; never tested against real `settings.json` |
| Ticket race conditions under concurrent calls | Medium | High | P3 RED uses `threading.Barrier`; atomic rename + fsync |
| Writer update races with an existing note change | Low | Critical | P4 binds update tickets to the current source hash and exact patch hash; guard rejects stale source with `OSW-401` before `Edit` |
| Run-id harness accidentally deletes a business note | Low | Critical | `purge_run_artifacts` refuses anything outside the run dir; pre/post snapshot hash check |
| Editing global `settings.json` directly | Medium | High | Plan pauses and forces `Skill(update-config)` workflow if any global change becomes necessary |
| Auto commit/push | Medium | Critical | Plan never auto-commits; every commit/push step is marked "only after user authorization" |
| Reading or exposing credentials | Low | Critical | Scope note `docs/credential-risk.md`; no diagnostic code references credential values |

---

## 23. What this plan does NOT do (by user policy)

- Does not modify existing business notes.
- Does not read, copy, or expose the known plaintext credential in the global settings file.
- Does not automatically remove legacy backups (`.backup-obsidian-suite/`) or duplicate local Obsidian skills — those are reported in `legacy-mapping.md` and require explicit user authorization.
- Does not commit, push, or publish automatically. Every step that would normally produce a commit ends with a "**only after user authorization**" marker.
- Does not edit `~/.claude/settings.json` env values directly — if a global config change becomes necessary later, it must go through `Skill(update-config)` writing to `settings.local.json`, with explicit user authorization.

---

## 24. Plan Skeleton (single-screen view)

```
P0  test harness + fixtures                                  → checkpoint
P1  canonical_path          (RED 8 cases → GREEN)            → checkpoint
P2  frontmatter/schema      (RED 10 cases → GREEN)           → checkpoint
P3  ticket_store            (RED 9 cases → GREEN)             → checkpoint
P4  deterministic writer    (RED 12 cases → GREEN)            → checkpoint
P5  PreToolUse guard        (RED 14 fixtures → GREEN)         → checkpoint
P6  PostToolUse Write/Edit  (RED 5 fixtures → GREEN)          → checkpoint
P7  PreCompact + Stop       (RED 5 fixtures → GREEN)          → checkpoint
P8  skill: writing          (RED 8 scenarios → GREEN)         → checkpoint
P9  skill: lifecycle        (RED 8 scenarios → GREEN)         → checkpoint
P10 skill: link             (RED 8 scenarios → GREEN)         → checkpoint
P11 skill: kepano-tools     (RED 5 scenarios → GREEN)         → checkpoint
P12 local-dev load + isolated-vault harness  (auth gate)      → checkpoint
P13 docs/legacy-mapping/CI/run-id-hygiene    (auth gates)     → checkpoint
P14 first-principles review + focused fixes (auth gate)       → final acceptance
```

Each row is independently reviewable. No phase depends on a later phase. The plan is intentionally "many small files" per the global coding-style rules; no production module is expected to exceed 400 lines.

---

## 25. Operator-Facing Summary

- **Time horizon**: 14 phases, each independently mergeable.
- **Files touched**: ~30 production files under `hooks/lib/`, `hooks/`, `skills/`, plus tests and docs.
- **Tests added**: ~80 test cases across unit, contract, scenario, and isolated-vault suites.
- **Coverage target**: ≥ 80 % (executable Python), enforced in CI and locally.
- **Completeness guarantee**: every task above names exact files, public interfaces, RED/GREEN commands, and a checkpoint artifact. The only intentionally excluded items are documented in §23.
- **Authorization gates**: §18 lists every step that pauses for explicit user authorization; none of them auto-proceed.

---

**End of plan.**
