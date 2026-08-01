"""P14 — RED tests for the shared critical-change detection helper.

Per ``task-P14.2-brief.md``, ``hooks.lib.critical_changes`` is the
single source of truth for:

- resolving the plugin root (``resolve_plugin_root``),
- matching git-style relative paths against the brief's hardcoded
  critical-path regex list (``matches_critical_path``),
- enumerating the working tree's critical-path changes
  (``get_critical_changes``),
- and combining the above with the vault's decision-note lookup to
  return the unresolved list (``unresolved_critical_changes``).

Plus the decision-note scanner (``find_decision_notes`` /
``has_matching_decision_today``) that the Stop and PreCompact hooks
share.

The required test surface (per the brief):

1. ``resolve_plugin_root`` returns the resolved env path when
   ``CLAUDE_PLUGIN_ROOT`` is set, and falls back to the
   file-relative ``hooks/..`` directory when it is not.
2. ``unresolved_critical_changes`` returns the working-tree critical
   changes for canned git-diff output (mocked ``subprocess.run``).
   With no covering decision note today → unresolved list equals the
   git-diff critical paths. With a covering decision note today →
   empty list.
3. All four critical-path regexes: assert match for expected
   relative and absolute paths; assert non-match for unrelated
   paths and for extension / shape variants that should NOT trigger.
4. Decision-note matching: filenames of the form
   ``decision-YYYY-MM-DD-*.md`` for ``today`` are detected; non-decision
   files and decision files from a different day are not.

Plus a small set of helpers locking the behavior of the path
normalizer, the rename-line parser, and the empty-input cases.
"""

from __future__ import annotations

import subprocess
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

import pytest

from hooks.lib import critical_changes

# ---------------------------------------------------------------------------
# resolve_plugin_root
# ---------------------------------------------------------------------------


def test_resolve_plugin_root_env_var_returns_resolved_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """When CLAUDE_PLUGIN_ROOT is set, resolve_plugin_root returns its resolved form."""
    monkeypatch.setenv(critical_changes.ENV_PLUGIN_ROOT, str(tmp_path))
    assert critical_changes.resolve_plugin_root() == tmp_path.resolve()


def test_resolve_plugin_root_env_var_with_relative_path_is_resolved(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A relative path in CLAUDE_PLUGIN_ROOT is still resolved (absolute)."""
    monkeypatch.setenv(critical_changes.ENV_PLUGIN_ROOT, ".")
    root = critical_changes.resolve_plugin_root()
    assert root.is_absolute()
    assert root.exists()


def test_resolve_plugin_root_fallback_to_module_location(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without CLAUDE_PLUGIN_ROOT, resolve_plugin_root falls back to the file's parents[1]."""
    monkeypatch.delenv(critical_changes.ENV_PLUGIN_ROOT, raising=False)
    fallback = Path(critical_changes.__file__).resolve().parents[1]
    assert critical_changes.resolve_plugin_root() == fallback


# ---------------------------------------------------------------------------
# matches_critical_path — all four brief-pinned regexes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "rel_path",
    [
        # RELATIVE — exactly the brief's four short forms.
        "CLAUDE.md",
        "hooks/hooks.json",
        "MEMORY.md",
        # RELATIVE — single-level .obsidian-suite/<x>/SKILL.md
        ".obsidian-suite/writing/SKILL.md",
        ".obsidian-suite/lifecycle/SKILL.md",
        # RELATIVE — nested .obsidian-suite/<a>/<b>/SKILL.md (the .+ matches multi-level)
        ".obsidian-suite/a/b/SKILL.md",
        ".obsidian-suite/a/b/c/d/SKILL.md",
        # ABSOLUTE — POSIX style.
        "/home/user/.claude/CLAUDE.md",
        "/home/user/.claude/hooks/hooks.json",
        "/home/user/.claude/MEMORY.md",
        "/home/user/.claude/.obsidian-suite/writing/SKILL.md",
        # ABSOLUTE — Windows drive-letter style (after backslash normalization).
        "C:/Users/foo/.claude/CLAUDE.md",
        "C:/Users/foo/.claude/MEMORY.md",
        "C:/Users/foo/.claude/hooks/hooks.json",
        "C:/Users/foo/.claude/.obsidian-suite/writing/SKILL.md",
    ],
)
def test_matches_critical_path_positive(rel_path: str) -> None:
    """Paths matching one of the 4 brief-pinned critical patterns return True."""
    assert critical_changes.matches_critical_path(rel_path) is True


@pytest.mark.parametrize(
    "rel_path",
    [
        # Unrelated Markdown files.
        "random.md",
        "README.md",
        "notes.md",
        "docs/foo.md",
        "scripts/notes.md",
        # Extension variants — close but not exact.
        "CLAUDE.txt",
        "CLAUDE.mdx",
        "CLAUDE.md.bak",
        "MEMORY.mdx",
        "MEMORY.txt",
        "hooks/hooks.yaml",
        "hooks/hooks.json.bak",
        # .obsidian-suite shape violations.
        # Missing intermediate component between .obsidian-suite and SKILL.md.
        ".obsidian-suite/SKILL.md",
        # Wrong leaf name — not SKILL.md.
        ".obsidian-suite/writing/index.md",
        ".obsidian-suite/writing/README.md",
        # SKILL.md at the wrong depth (top-level).
        "SKILL.md",
        "writing/SKILL.md",
        # Filename-only collision (no preceding separator) — the regex uses
        # ``re.search`` for ``(?:^|/)``, so "CLAUDE.md" anywhere in the path
        # DOES match. These below are filenames whose stem is wrong:
        "foo/MEMORY.txt",
        "subdir/CLAUDE.txt",
        "x/MEMORY.mdx",
        "x/.obsidian-suite/writing/README.md",
        # Note: plugins/CLAUDE.md and .claude/MEMORY.md DO match by design
        # — the regex only requires the filename to end with the exact name
        # after a separator or at the start. Negative coverage for that
        # boolean lives in the positives test (absolute / nested paths).
    ],
)
def test_matches_critical_path_negative(rel_path: str) -> None:
    """Paths that are NOT in the brief's 4-pattern list return False."""
    assert critical_changes.matches_critical_path(rel_path) is False


def test_matches_critical_path_normalizes_backslashes() -> None:
    """Windows backslashes are normalized to forward slashes before matching."""
    assert critical_changes.matches_critical_path(r"C:\Users\foo\.claude\CLAUDE.md") is True
    assert critical_changes.matches_critical_path(r"C:\Users\foo\.claude\hooks\hooks.json") is True
    assert critical_changes.matches_critical_path(r"C:\Users\foo\.claude\MEMORY.md") is True
    assert (
        critical_changes.matches_critical_path(
            r"C:\Users\foo\.claude\.obsidian-suite\writing\SKILL.md"
        )
        is True
    )


def test_matches_critical_path_normalizes_leading_dot_slash() -> None:
    """A leading './' or '.\\' is stripped before matching."""
    assert critical_changes.matches_critical_path("./CLAUDE.md") is True
    assert critical_changes.matches_critical_path(".\\CLAUDE.md") is True
    # Multiple leading './' pieces keep stripping.
    assert critical_changes.matches_critical_path("././CLAUDE.md") is True
    # But the inner path still must match.
    assert critical_changes.matches_critical_path("./random.md") is False


# ---------------------------------------------------------------------------
# get_critical_changes — mocked subprocess
# ---------------------------------------------------------------------------


def _fake_plugin_root(tmp_path: Path) -> Path:
    """Create a fake plugin root with a .git/ marker (no real git needed)."""
    (tmp_path / ".git").mkdir()
    return tmp_path


_CANNED_PORCELAIN = """\
 M CLAUDE.md
 M hooks/hooks.json
 M MEMORY.md
 M .obsidian-suite/writing/SKILL.md
M  other-file.txt
A  scripts/new_thing.py
?? docs/draft.md
"""


def _canned_completed_process(stdout: str, returncode: int = 0) -> subprocess.CompletedProcess:
    """Build a fake CompletedProcess mirroring git --porcelain output."""
    return subprocess.CompletedProcess(
        args=["git"],
        returncode=returncode,
        stdout=stdout,
        stderr="",
    )


def test_get_critical_changes_filters_to_critical_paths(tmp_path: Path) -> None:
    """Only the four critical-pattern paths survive filtering."""
    plugin_root = _fake_plugin_root(tmp_path)
    with mock.patch.object(
        critical_changes.subprocess,
        "run",
        return_value=_canned_completed_process(_CANNED_PORCELAIN),
    ):
        changes = critical_changes.get_critical_changes(plugin_root)
    rel_paths = sorted(c.rel_path for c in changes)
    assert rel_paths == [
        ".obsidian-suite/writing/SKILL.md",
        "CLAUDE.md",
        "MEMORY.md",
        "hooks/hooks.json",
    ]
    # All carried statuses should match the porcelain two-character prefix.
    statuses = {c.status for c in changes}
    assert " M" in statuses  # the four critical edits are all " M"


def test_get_critical_changes_skips_lines_shorter_than_three(tmp_path: Path) -> None:
    """Lines < 3 chars (no status+space+path) are skipped, not crashed on."""
    plugin_root = _fake_plugin_root(tmp_path)
    canned = "?\n??\n M CLAUDE.md\n"  # '?' and '??' are intentionally malformed lines.
    with mock.patch.object(
        critical_changes.subprocess,
        "run",
        return_value=_canned_completed_process(canned),
    ):
        changes = critical_changes.get_critical_changes(plugin_root)
    assert [c.rel_path for c in changes] == ["CLAUDE.md"]


def test_get_critical_changes_unpacks_rename_targets(tmp_path: Path) -> None:
    """Renames (old -> new) are unpacked to the NEW path before matching."""
    plugin_root = _fake_plugin_root(tmp_path)
    canned = "R  old/path/CLAUDE.md -> hooks/hooks.json\n"
    with mock.patch.object(
        critical_changes.subprocess,
        "run",
        return_value=_canned_completed_process(canned),
    ):
        changes = critical_changes.get_critical_changes(plugin_root)
    # The new path is hooks/hooks.json, which IS critical.
    assert [c.rel_path for c in changes] == ["hooks/hooks.json"]


def test_get_critical_changes_no_changes_returns_empty(tmp_path: Path) -> None:
    """When git status --porcelain reports nothing, the change list is empty."""
    plugin_root = _fake_plugin_root(tmp_path)
    with mock.patch.object(
        critical_changes.subprocess,
        "run",
        return_value=_canned_completed_process(""),
    ):
        assert critical_changes.get_critical_changes(plugin_root) == []


def test_get_critical_changes_missing_git_dir_returns_empty(tmp_path: Path) -> None:
    """Missing .git/ means the helper returns [] without touching subprocess."""
    # No .git/ directory here on purpose.
    with mock.patch.object(
        critical_changes.subprocess,
        "run",
    ) as mock_run:
        assert critical_changes.get_critical_changes(tmp_path) == []
    mock_run.assert_not_called()


def test_get_critical_changes_non_zero_return_code_returns_empty(tmp_path: Path) -> None:
    """A non-zero git return code yields [] (the hook downgrades to echo-stdin)."""
    plugin_root = _fake_plugin_root(tmp_path)
    with mock.patch.object(
        critical_changes.subprocess,
        "run",
        return_value=_canned_completed_process("", returncode=128),
    ):
        assert critical_changes.get_critical_changes(plugin_root) == []


def test_get_critical_changes_subprocess_timeout_returns_empty(tmp_path: Path) -> None:
    """A subprocess.TimeoutExpired is treated as 'no changes', not raised."""
    plugin_root = _fake_plugin_root(tmp_path)
    with mock.patch.object(
        critical_changes.subprocess,
        "run",
        side_effect=subprocess.TimeoutExpired(cmd="git", timeout=5),
    ):
        assert critical_changes.get_critical_changes(plugin_root) == []


# ---------------------------------------------------------------------------
# find_decision_notes / has_matching_decision_today
# ---------------------------------------------------------------------------


def test_find_decision_notes_matches_today_prefix(tmp_path: Path) -> None:
    """decision-YYYY-MM-DD-*.md is detected for the supplied day."""
    today = date(2026, 8, 1)
    processed = tmp_path / "00-Inbox" / "processed"
    processed.mkdir(parents=True)
    expected = processed / "decision-2026-08-01-ai-manga-workflow-optimization.md"
    expected.write_text("# decision\n", encoding="utf-8")
    # Files for OTHER days must be ignored.
    (processed / "decision-2026-07-31-other.md").write_text("# old\n", encoding="utf-8")
    (processed / "README.md").write_text("# not a decision\n", encoding="utf-8")

    notes = critical_changes.find_decision_notes(tmp_path, today)

    assert [n.rel_path for n in notes] == [str(expected.resolve())]
    assert all(n.modified_on == today for n in notes)


def test_find_decision_notes_missing_vault_returns_empty(tmp_path: Path) -> None:
    """A None or missing vault root yields an empty list, not an error."""
    assert critical_changes.find_decision_notes(None, date.today()) == []
    assert critical_changes.find_decision_notes(tmp_path / "does-not-exist", date.today()) == []


def test_find_decision_notes_missing_processed_dir_returns_empty(tmp_path: Path) -> None:
    """A vault root without 00-Inbox/processed/ yields []."""
    assert critical_changes.find_decision_notes(tmp_path, date.today()) == []


def test_has_matching_decision_today_true_when_note_exists(tmp_path: Path) -> None:
    """has_matching_decision_today is True iff find_decision_notes returned a hit."""
    today = date(2026, 8, 1)
    processed = tmp_path / "00-Inbox" / "processed"
    processed.mkdir(parents=True)
    (processed / f"decision-{today.isoformat()}-anything.md").write_text(
        "# decision\n", encoding="utf-8"
    )
    assert critical_changes.has_matching_decision_today(tmp_path, today) is True


def test_has_matching_decision_today_false_when_only_other_days(
    tmp_path: Path,
) -> None:
    """Decision notes from a different day do not satisfy has_matching_decision_today."""
    today = date(2026, 8, 1)
    processed = tmp_path / "00-Inbox" / "processed"
    processed.mkdir(parents=True)
    (processed / "decision-2026-07-31-other.md").write_text("# old\n", encoding="utf-8")
    assert critical_changes.has_matching_decision_today(tmp_path, today) is False


def test_has_matching_decision_today_false_when_vault_missing() -> None:
    """No vault at all => False."""
    assert critical_changes.has_matching_decision_today(None, date.today()) is False


# ---------------------------------------------------------------------------
# unresolved_critical_changes — end-to-end (mocked subprocess)
# ---------------------------------------------------------------------------


def test_unresolved_critical_changes_returns_changes_when_no_decision(
    tmp_path: Path,
) -> None:
    """No covering decision today => the full critical list comes through."""
    plugin_root = _fake_plugin_root(tmp_path)
    # Vault exists, processed/ exists, but contains NO decision note for today.
    vault_root = tmp_path / "vault_no_decision"
    (vault_root / "00-Inbox" / "processed").mkdir(parents=True)
    today = date(2026, 8, 1)
    with mock.patch.object(
        critical_changes.subprocess,
        "run",
        return_value=_canned_completed_process(_CANNED_PORCELAIN),
    ):
        unresolved = critical_changes.unresolved_critical_changes(plugin_root, vault_root, today)

    assert {c.rel_path for c in unresolved} == {
        "CLAUDE.md",
        "hooks/hooks.json",
        "MEMORY.md",
        ".obsidian-suite/writing/SKILL.md",
    }


def test_unresolved_critical_changes_empty_when_decision_present(
    tmp_path: Path,
) -> None:
    """A single decision note dated today collapses ALL unresolved changes."""
    plugin_root = _fake_plugin_root(tmp_path)
    vault_root = tmp_path / "vault_with_decision"
    processed = vault_root / "00-Inbox" / "processed"
    processed.mkdir(parents=True)
    today = date(2026, 8, 1)
    (processed / f"decision-{today.isoformat()}-anything.md").write_text(
        "# decision\n", encoding="utf-8"
    )

    with mock.patch.object(
        critical_changes.subprocess,
        "run",
        return_value=_canned_completed_process(_CANNED_PORCELAIN),
    ):
        unresolved = critical_changes.unresolved_critical_changes(plugin_root, vault_root, today)

    # The brief pins: a single covering note can satisfy MANY critical
    # changes — the unresolved list is empty.
    assert unresolved == []


def test_unresolved_critical_changes_empty_when_no_critical_changes(
    tmp_path: Path,
) -> None:
    """If git --porcelain reports nothing critical, the helper returns []."""
    plugin_root = _fake_plugin_root(tmp_path)
    vault_root = tmp_path / "vault_no_changes"
    (vault_root / "00-Inbox" / "processed").mkdir(parents=True)
    today = date(2026, 8, 1)
    non_critical_porcelain = "M  random.md\n?? unrelated.txt\n"
    with mock.patch.object(
        critical_changes.subprocess,
        "run",
        return_value=_canned_completed_process(non_critical_porcelain),
    ):
        unresolved = critical_changes.unresolved_critical_changes(plugin_root, vault_root, today)
    assert unresolved == []


def test_unresolved_critical_changes_returns_changes_when_decision_is_other_day(
    tmp_path: Path,
) -> None:
    """A decision note dated YESTERDAY does NOT cover today's changes."""
    plugin_root = _fake_plugin_root(tmp_path)
    vault_root = tmp_path / "vault_other_day"
    processed = vault_root / "00-Inbox" / "processed"
    processed.mkdir(parents=True)
    today = date(2026, 8, 1)
    yesterday = today - timedelta(days=1)
    (processed / f"decision-{yesterday.isoformat()}-stale.md").write_text(
        "# stale\n", encoding="utf-8"
    )

    with mock.patch.object(
        critical_changes.subprocess,
        "run",
        return_value=_canned_completed_process(_CANNED_PORCELAIN),
    ):
        unresolved = critical_changes.unresolved_critical_changes(plugin_root, vault_root, today)

    assert {c.rel_path for c in unresolved} == {
        "CLAUDE.md",
        "hooks/hooks.json",
        "MEMORY.md",
        ".obsidian-suite/writing/SKILL.md",
    }


# ---------------------------------------------------------------------------
# DTO shape — frozen dataclasses carry the documented fields
# ---------------------------------------------------------------------------


def test_critical_change_is_frozen_with_required_fields() -> None:
    """CriticalChange is a frozen dataclass with rel_path + status."""
    change = critical_changes.CriticalChange(rel_path="CLAUDE.md", status=" M")
    assert change.rel_path == "CLAUDE.md"
    assert change.status == " M"
    with pytest.raises((AttributeError, TypeError)):
        # Frozen dataclass: assignment raises FrozenInstanceError (AttributeError).
        change.rel_path = "MEMORY.md"  # type: ignore[misc]


def test_decision_note_is_frozen_with_required_fields() -> None:
    """DecisionNote is a frozen dataclass with rel_path + modified_on."""
    sample = critical_changes.DecisionNote(
        rel_path="/tmp/decision.md", modified_on=date(2026, 8, 1)
    )
    assert sample.rel_path == "/tmp/decision.md"
    assert sample.modified_on == date(2026, 8, 1)


# ---------------------------------------------------------------------------
# Diagnostic-code constants — locked to the brief's surface
# ---------------------------------------------------------------------------


def test_diagnostic_constants_have_brief_pinned_values() -> None:
    """The diagnostic codes must match the brief's pinned strings."""
    assert critical_changes.OSL_010 == "OSL-010"
    assert critical_changes.OSL_020 == "OSL-020"
    assert critical_changes.OSL_030 == "OSL-030"
    assert critical_changes.ENV_STOP_BYPASS == "OBSIDIAN_SUITE_STOP_BYPASS"
    assert critical_changes.ENV_PLUGIN_ROOT == "CLAUDE_PLUGIN_ROOT"
