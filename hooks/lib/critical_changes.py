r"""Critical-path change detection for the P7 hooks (PreCompact + Stop).

Detects uncommitted changes to critical plugin files by querying the
plugin's own git working tree (``git status --porcelain``). The
detection is paired with the operator's vault ``00-Inbox/processed/decision-YYYY-MM-DD-*.md``
files to decide whether each critical change has a matching decision
note from today.

Hard rules pinned by the brief:

- **NEVER** reads ``~/.claude/settings.json`` or
  ``~/.claude/hooks/hooks.json``. Detection uses the plugin's own
  ``.git`` directory.
- The list of critical relative paths is hardcoded so the contract is
  locked at this module's surface:

  * ``CLAUDE.md``
  * ``hooks/hooks.json``
  * ``MEMORY.md``
  * ``*.obsidian-suite/**/SKILL.md``

- ``OBSIDIAN_SUITE_STOP_BYPASS=1`` is the only legitimate bypass; the
  caller wires it in via env.
- Detection tolerates a missing / non-git plugin root: it returns an
  empty change list rather than raising. The hooks themselves then
  downgrade to "echo stdin, exit 0".

Diagnostic codes owned by the change-detection surface (used by
``post_edit_critical_rules.py``, ``pre_compact_decisions.py``, and
``stop_decision_coverage.py``):

- ``OSL-010`` — post-edit critical reminder (PostToolUse:Edit)
- ``OSL-020`` — pre-compact pending decisions (PreCompact)
- ``OSL-030`` — stop: missing decision (Stop; hard block)

These constants are re-exported here so the helper module owns their
canonical definition; the four hook scripts import them.
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from datetime import date
from pathlib import Path

# ---------------------------------------------------------------------------
# Diagnostic codes owned by the change-detection layer
# ---------------------------------------------------------------------------

OSL_010: str = "OSL-010"  # post-edit critical reminder (PostToolUse:Edit)
OSL_020: str = "OSL-020"  # pre-compact pending decisions (PreCompact)
OSL_030: str = "OSL-030"  # stop: missing decision (Stop; hard block)

# ---------------------------------------------------------------------------
# Env knobs
# ---------------------------------------------------------------------------

ENV_STOP_BYPASS: str = "OBSIDIAN_SUITE_STOP_BYPASS"
ENV_PLUGIN_ROOT: str = "CLAUDE_PLUGIN_ROOT"

# ---------------------------------------------------------------------------
# Critical-path patterns (the brief's hardcoded list)
# ---------------------------------------------------------------------------

#: Critical-path patterns. Each entry is a tuple of compiled
#: regexes; a path matches the entry if ANY regex matches. Each
#: entry has TWO regexes (basename + suffix) so the matcher accepts
#: both relative paths (``CLAUDE.md``, ``hooks/hooks.json``) and
#: absolute paths (``/home/user/.claude/CLAUDE.md``).
_CRITICAL_PATTERNS: tuple[tuple[str, tuple[re.Pattern[str], ...]], ...] = (
    (
        "CLAUDE.md",
        (
            re.compile(r"(?:^|/)CLAUDE\.md$"),
            re.compile(r"^CLAUDE\.md$"),
        ),
    ),
    (
        "hooks/hooks.json",
        (
            re.compile(r"(?:^|/)hooks/hooks\.json$"),
            re.compile(r"^hooks/hooks\.json$"),
        ),
    ),
    (
        "MEMORY.md",
        (
            re.compile(r"(?:^|/)MEMORY\.md$"),
            re.compile(r"^MEMORY\.md$"),
        ),
    ),
    (
        ".obsidian-suite/**/SKILL.md",
        (
            # ``.obsidian-suite/<anything>/SKILL.md`` — match the full suffix.
            re.compile(r"(?:^|/)\.obsidian-suite/.+/SKILL\.md$"),
        ),
    ),
)


def _normalize_critical_path(rel_path: str) -> str:
    """Normalize a git-style relative path: forward slashes, no leading ``./``."""
    out = rel_path.replace("\\", "/")
    # ``str.lstrip("./")`` strips ANY combination of ``.`` and ``/``,
    # which is not what we want — we want to strip a single leading
    # ``./`` (or ``.\\``) prefix only. Use a while loop.
    while out.startswith("./") or out.startswith(".\\"):
        out = out[2:]
    return out


def matches_critical_path(rel_path: str) -> bool:
    """Return True if ``rel_path`` matches one of the critical-path patterns.

    Public so the PostToolUse:Edit hook can apply the same regex list
    against its ``tool_input.file_path`` without re-importing the
    private tuple. Accepts both relative (``CLAUDE.md``) and absolute
    (``/home/user/.claude/CLAUDE.md``) paths.
    """
    norm = _normalize_critical_path(rel_path)
    for _label, patterns in _CRITICAL_PATTERNS:
        if any(p.search(norm) for p in patterns):
            return True
    return False


# ---------------------------------------------------------------------------
# DTOs
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CriticalChange:
    """A single critical-path change detected in the working tree."""

    rel_path: str
    status: str  # two-character porcelain status, e.g. "M", "A", "??"


@dataclass(frozen=True)
class DecisionNote:
    """A decision note in the vault's ``00-Inbox/processed/``."""

    rel_path: str
    modified_on: date


# ---------------------------------------------------------------------------
# Git detection
# ---------------------------------------------------------------------------


def _run_git_status(plugin_root: Path) -> str | None:
    """Run ``git status --porcelain`` in ``plugin_root``. Return stdout or None.

    Returns ``None`` when the plugin root is not a git repo, git is not
    on PATH, or the subprocess errors. Callers treat ``None`` as
    "no changes detected" (echo-stdin / advisory).
    """
    if not (plugin_root / ".git").exists():
        return None
    try:
        result = subprocess.run(
            [
                "git",
                "-C",
                str(plugin_root),
                "status",
                "--porcelain",
                "--untracked-files=normal",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout


def get_critical_changes(plugin_root: Path) -> list[CriticalChange]:
    """Return critical-path changes detected in the plugin's working tree.

    Empty list on a missing / non-git plugin root or when no critical
    paths have changed.
    """
    stdout = _run_git_status(plugin_root)
    if not stdout:
        return []
    changes: list[CriticalChange] = []
    for line in stdout.splitlines():
        if len(line) < 3:
            continue
        status = line[:2]
        rel_path = line[3:].strip()
        # Renames appear as ``old -> new``; the new path is what we care about.
        if " -> " in rel_path:
            rel_path = rel_path.split(" -> ", 1)[1]
        if matches_critical_path(rel_path):
            changes.append(CriticalChange(rel_path=rel_path, status=status))
    return changes


# ---------------------------------------------------------------------------
# Decision-note lookup
# ---------------------------------------------------------------------------


def find_decision_notes(vault_root: Path | None, day: date) -> list[DecisionNote]:
    """Return decision notes in ``vault_root/00-Inbox/processed/`` for ``day``.

    Filename pattern: ``decision-YYYY-MM-DD-*.md``. Empty list when
    the vault root is missing or the processed dir does not exist.
    """
    if vault_root is None or not vault_root.exists():
        return []
    processed = vault_root / "00-Inbox" / "processed"
    if not processed.is_dir():
        return []
    prefix = f"decision-{day.isoformat()}-"
    notes: list[DecisionNote] = []
    for path in sorted(processed.glob("decision-*.md")):
        if not path.name.startswith(prefix):
            continue
        try:
            modified = date.fromtimestamp(path.stat().st_mtime)
        except (OSError, ValueError):
            continue
        notes.append(DecisionNote(rel_path=str(path), modified_on=modified))
    return notes


def has_matching_decision_today(
    vault_root: Path | None,
    today: date,
) -> bool:
    """Return True if at least one decision note dated ``today`` exists.

    The brief does not pin a 1-to-1 mapping between critical changes
    and decision notes — a single note can cover multiple changes —
    so any decision note from today is treated as a covering note.
    """
    return bool(find_decision_notes(vault_root, today))


def unresolved_critical_changes(
    plugin_root: Path,
    vault_root: Path | None,
    today: date,
) -> list[CriticalChange]:
    """Return critical-path changes WITHOUT a covering decision note today."""
    changes = get_critical_changes(plugin_root)
    if not changes:
        return []
    if has_matching_decision_today(vault_root, today):
        return []
    return changes


# ---------------------------------------------------------------------------
# Plugin root resolution
# ---------------------------------------------------------------------------


def resolve_plugin_root() -> Path:
    """Return the plugin root, preferring ``CLAUDE_PLUGIN_ROOT`` over defaults.

    The env var is the contract that ``hooks/hooks.json`` honors when
    invoking the script. Falls back to deriving from this file's
    location (``hooks/lib/critical_changes.py`` → parent is
    ``hooks/`` → parent is the plugin root).
    """
    env_root = os.environ.get(ENV_PLUGIN_ROOT)
    if env_root:
        return Path(env_root).resolve()
    return Path(__file__).resolve().parents[1]


__all__ = [
    "CriticalChange",
    "DecisionNote",
    "ENV_PLUGIN_ROOT",
    "ENV_STOP_BYPASS",
    "OSL_010",
    "OSL_020",
    "OSL_030",
    "find_decision_notes",
    "get_critical_changes",
    "has_matching_decision_today",
    "matches_critical_path",
    "resolve_plugin_root",
    "unresolved_critical_changes",
]
