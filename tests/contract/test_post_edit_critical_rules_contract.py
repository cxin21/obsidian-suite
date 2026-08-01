"""P6.3 — RED contract tests for the PostToolUse:Edit critical-rules hook.

Per ``task-P6.2-brief.md``, ``hooks/post_edit_critical_rules.py`` reads
stdin JSON describing an Edit tool call. When the edit touched a
critical-path file (``CLAUDE.md``, ``hooks/hooks.json``, ``MEMORY.md``,
or ``*.obsidian-suite/**/SKILL.md``), the hook emits
``hookSpecificOutput.additionalContext`` reminding the operator to
create a decision note.

Each fixture under ``tests/fixtures/hook_input/post_edit_critical_rules_*.json``
corresponds to exactly one test. The contract test loads the fixture,
runs the hook as a subprocess, and asserts on the structured response.

Hard rules pinned by the brief:

- Diagnostic code: ``OSL-010`` (advisory only; never blocks).
- The critical-path regex list is the hardcoded contract owned by
  :mod:`hooks.lib.critical_changes`; the hook imports
  :func:`matches_critical_path` so the list is shared with PreCompact
  and Stop.
- Edits to non-critical paths and malformed stdin echo unchanged
  with exit 0.
- The hook NEVER blocks or denies; it only emits a reminder.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

# ---------------------------------------------------------------------------
# Constants pinned by the brief
# ---------------------------------------------------------------------------

REPO_ROOT: Path = Path(__file__).resolve().parents[2]
HOOK_SCRIPT: Path = REPO_ROOT / "hooks" / "post_edit_critical_rules.py"
FIXTURES_DIR: Path = REPO_ROOT / "tests" / "fixtures" / "hook_input"

#: Diagnostic code owned by the post_edit_critical_rules hook (P6).
OSL_010: str = "OSL-010"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _load_fixture(name: str) -> dict[str, Any]:
    """Load a fixture as a parsed JSON dict."""
    raw = (FIXTURES_DIR / f"{name}.json").read_text(encoding="utf-8")
    return json.loads(raw)


def _run_hook(
    payload: str | dict[str, Any],
    *,
    env: dict[str, str],
    timeout: int = 15,
) -> tuple[int, str, str]:
    """Run ``hooks/post_edit_critical_rules.py`` as a subprocess."""
    if not isinstance(payload, str):
        payload = json.dumps(payload)
    proc = subprocess.run(
        [sys.executable, str(HOOK_SCRIPT)],
        input=payload,
        capture_output=True,
        text=True,
        env=env,
        timeout=timeout,
    )
    return proc.returncode, proc.stdout, proc.stderr


@pytest.fixture
def hook_env() -> dict[str, Any]:
    """Return a clean copy of ``os.environ`` for hook subprocesses."""
    return os.environ.copy()


# ---------------------------------------------------------------------------
# 1. post_edit_critical_rules_claudemd — emit additionalContext
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_post_edit_critical_rules_claudemd_emits_reminder(
    hook_env: dict[str, str],
) -> None:
    """An Edit whose ``file_path`` matches ``CLAUDE.md`` emits the
    critical-path reminder with diagnostic code ``OSL-010``."""
    fixture = _load_fixture("post_edit_critical_rules_claudemd")
    rc, stdout, stderr = _run_hook(fixture, env=hook_env)
    assert rc == 0, f"unexpected exit code: rc={rc} stderr={stderr}"
    out = json.loads(stdout)
    hook_out = out["hookSpecificOutput"]
    assert hook_out["hookEventName"] == "PostToolUse"
    assert "additionalContext" in hook_out
    event = hook_out["critical_edit_event"]
    assert event["event"] == "post_edit_critical_rules"
    assert event["diagnostic_code"] == OSL_010
    # Path is normalized to forward slashes + no leading ``./``.
    assert event["file_path"] == "/home/user/.claude/CLAUDE.md"
    assert "CLAUDE.md" in hook_out["additionalContext"]


# ---------------------------------------------------------------------------
# 2. post_edit_critical_rules_normal_file — echo stdin, exit 0
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_post_edit_critical_rules_normal_file_echoes_stdin(
    hook_env: dict[str, str],
) -> None:
    """An Edit whose ``file_path`` does NOT match a critical-path
    pattern echoes stdin unchanged and exits 0."""
    fixture = _load_fixture("post_edit_critical_rules_normal_file")
    raw_in = json.dumps(fixture)
    rc, stdout, stderr = _run_hook(raw_in, env=hook_env)
    assert rc == 0, f"unexpected exit code: rc={rc} stderr={stderr}"
    assert stdout == raw_in, (
        f"expected echoed stdin for non-critical path; got {stdout!r}; "
        "the hook must not surface a reminder for non-critical edits"
    )


# ---------------------------------------------------------------------------
# 3. post_edit_critical_rules_malformed — exit 0, echo stdin
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_post_edit_critical_rules_malformed_echoes_stdin(
    hook_env: dict[str, str],
) -> None:
    """Malformed stdin (not JSON) is echoed unchanged with exit 0."""
    raw_template = (FIXTURES_DIR / "post_edit_critical_rules_malformed.json").read_text(
        encoding="utf-8"
    )
    rc, stdout, stderr = _run_hook(raw_template, env=hook_env)
    assert rc == 0, f"expected exit 0 for malformed stdin, got {rc}: {stderr}"
    assert stdout == raw_template, (
        f"expected echoed stdin; got stdout={stdout!r}; "
        "the hook must not raise on malformed input"
    )


# ---------------------------------------------------------------------------
# Additional coverage: hooks.json, MEMORY.md, plugin SKILL.md all trigger
# ---------------------------------------------------------------------------


@pytest.mark.contract
@pytest.mark.parametrize(
    "file_path",
    [
        "/home/user/.claude/hooks/hooks.json",
        "/home/user/MEMORY.md",
        "/srv/plugins/.obsidian-suite/skills/writing/SKILL.md",
    ],
    ids=["hooks.json", "MEMORY.md", "obsidian-suite-SKILL.md"],
)
def test_post_edit_critical_rules_other_paths_emit_reminder(
    hook_env: dict[str, str], file_path: str
) -> None:
    """Each of the four hardcoded critical-path patterns emits the
    OSL-010 reminder when present as the Edit target."""
    fixture = {
        "tool_name": "Edit",
        "tool_input": {
            "file_path": file_path,
            "old_string": "old",
            "new_string": "new",
        },
        "tool_response": {"success": True},
    }
    rc, stdout, stderr = _run_hook(fixture, env=hook_env)
    assert rc == 0, f"unexpected exit code: rc={rc} stderr={stderr}"
    out = json.loads(stdout)
    assert out["hookSpecificOutput"]["critical_edit_event"]["diagnostic_code"] == OSL_010
