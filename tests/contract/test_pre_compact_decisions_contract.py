"""P7.3 — RED contract tests for the PreCompact decisions hook.

Per ``task-P7.1-brief.md``, ``hooks/pre_compact_decisions.py`` reads
stdin JSON describing an upcoming compaction. When the plugin's own
working tree has uncommitted critical-path changes
(``CLAUDE.md``, ``hooks/hooks.json``, ``MEMORY.md``,
``*.obsidian-suite/**/SKILL.md``) WITHOUT a matching decision note
dated today under the operator's vault
``00-Inbox/processed/decision-YYYY-MM-DD-*.md``, the hook emits
``hookSpecificOutput.additionalContext`` listing the unresolved
changes. Diagnostic code: ``OSL-020``. Exit 0 — advisory only.

Each fixture under ``tests/fixtures/hook_input/pre_compact_*.json``
corresponds to exactly one test. The contract test sets up an
isolated plugin working tree (with a ``.git`` directory) and an
isolated vault root via ``tmp_path``, then runs the hook as a
subprocess.

Hard rules pinned by the brief:

- Critical-path detection uses the plugin's own ``.git`` directory —
  the hook NEVER reads ``~/.claude/settings.json`` or
  ``~/.claude/hooks/hooks.json``.
- The list of critical relative paths is hardcoded.
- ``OBSIDIAN_VAULT_ROOT`` env var points the hook at the test's
  isolated vault (where the decision notes are expected to live).
- The hook emits ``additionalContext`` (advisory) when changes are
  unresolved; otherwise it echoes stdin. Exit 0 in both cases.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Any

import pytest

# ---------------------------------------------------------------------------
# Constants pinned by the brief
# ---------------------------------------------------------------------------

REPO_ROOT: Path = Path(__file__).resolve().parents[2]
HOOK_SCRIPT: Path = REPO_ROOT / "hooks" / "pre_compact_decisions.py"
FIXTURES_DIR: Path = REPO_ROOT / "tests" / "fixtures" / "hook_input"

#: Diagnostic code owned by the pre_compact_decisions hook (P7).
OSL_020: str = "OSL-020"

ENV_VAULT_ROOT: str = "OBSIDIAN_VAULT_ROOT"
ENV_PLUGIN_ROOT: str = "CLAUDE_PLUGIN_ROOT"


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
    """Run ``hooks/pre_compact_decisions.py`` as a subprocess."""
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


def _init_git_repo(plugin_root: Path) -> None:
    """Initialize a git repo at ``plugin_root`` with one empty commit.

    The pre_compact hook uses ``git status --porcelain`` to detect
    changes; without a git repo (or before the first commit) the
    porcelain output is unreliable. We commit an empty tree so
    subsequent edits produce reliable porcelain lines.
    """
    subprocess.run(
        ["git", "init", "--quiet", "--initial-branch=main", str(plugin_root)],
        check=True,
        capture_output=True,
    )
    # Configure a local user so the initial commit does not fail.
    subprocess.run(
        ["git", "-C", str(plugin_root), "config", "user.email", "test@example.com"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(plugin_root), "config", "user.name", "Test"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(plugin_root), "commit", "--allow-empty", "-m", "init"],
        check=True,
        capture_output=True,
    )


@pytest.fixture
def isolated_plugin_and_vault(tmp_path: Path) -> dict[str, Any]:
    """Build an isolated plugin working tree and vault root.

    Returns a dict with ``plugin_root``, ``vault``, ``env`` (the
    subprocess environment), and helpers to manipulate the working
    tree (touch a file to make it show as "unstaged" in
    ``git status --porcelain``).
    """
    plugin_root = tmp_path / "plugin"
    plugin_root.mkdir()
    _init_git_repo(plugin_root)

    vault = tmp_path / "vault"
    vault.mkdir()
    processed = vault / "00-Inbox" / "processed"
    processed.mkdir(parents=True)

    env = os.environ.copy()
    env[ENV_VAULT_ROOT] = str(vault)
    env[ENV_PLUGIN_ROOT] = str(plugin_root)

    def touch(rel_path: str, content: str = "") -> None:
        """Create ``plugin_root/rel_path`` so it shows as untracked/added."""
        target = plugin_root / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    def write_today_decision() -> None:
        """Create a decision note dated today in the vault."""
        today_str = date.today().isoformat()
        note = processed / f"decision-{today_str}-test.md"
        note.write_text("# decision\n", encoding="utf-8")

    return {
        "plugin_root": plugin_root,
        "vault": vault,
        "env": env,
        "touch": touch,
        "write_today_decision": write_today_decision,
    }


# ---------------------------------------------------------------------------
# 1. pre_compact_with_pending_decisions — emit additionalContext
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_pre_compact_with_pending_decisions_emits_advisory(
    isolated_plugin_and_vault: dict[str, Any],
) -> None:
    """A PreCompact invocation with one or more uncommitted critical-
    path changes AND no covering decision note today emits
    ``hookSpecificOutput.additionalContext`` with the unresolved
    changes. Diagnostic code: ``OSL-020``. Exit 0."""
    fixture = _load_fixture("pre_compact_with_pending_decisions")
    # Touch CLAUDE.md so git status shows it as untracked.
    isolated_plugin_and_vault["touch"]("CLAUDE.md", "# new content\n")
    rc, stdout, stderr = _run_hook(fixture, env=isolated_plugin_and_vault["env"])
    assert rc == 0, f"unexpected exit code: rc={rc} stderr={stderr}"
    out = json.loads(stdout)
    hook_out = out["hookSpecificOutput"]
    assert hook_out["hookEventName"] == "PreCompact"
    assert "additionalContext" in hook_out
    event = hook_out["precompact_event"]
    assert event["event"] == "pre_compact_decisions"
    assert event["diagnostic_code"] == OSL_020
    assert "CLAUDE.md" in event["unresolved_changes"]


# ---------------------------------------------------------------------------
# 2. pre_compact_clean — echo stdin, exit 0
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_pre_compact_clean_echoes_stdin(
    isolated_plugin_and_vault: dict[str, Any],
) -> None:
    """A PreCompact invocation with no uncommitted critical-path
    changes echoes stdin unchanged and exits 0."""
    fixture = _load_fixture("pre_compact_clean")
    raw_in = json.dumps(fixture)
    rc, stdout, stderr = _run_hook(raw_in, env=isolated_plugin_and_vault["env"])
    assert rc == 0, f"unexpected exit code: rc={rc} stderr={stderr}"
    assert stdout == raw_in, (
        f"expected echoed stdin for clean state; got {stdout!r}; "
        "the hook must not emit additionalContext when no critical changes exist"
    )


# ---------------------------------------------------------------------------
# Additional coverage: a covering decision note suppresses the advisory
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_pre_compact_with_pending_changes_but_covering_decision_note_echoes_stdin(
    isolated_plugin_and_vault: dict[str, Any],
) -> None:
    """When a critical-path change exists AND a decision note dated
    today covers it, the hook echoes stdin (no advisory)."""
    fixture = _load_fixture("pre_compact_with_pending_decisions")
    isolated_plugin_and_vault["touch"]("CLAUDE.md", "# content\n")
    isolated_plugin_and_vault["write_today_decision"]()
    raw_in = json.dumps(fixture)
    rc, stdout, stderr = _run_hook(raw_in, env=isolated_plugin_and_vault["env"])
    assert rc == 0, f"unexpected exit code: rc={rc} stderr={stderr}"
    assert stdout == raw_in, (
        f"expected echoed stdin when a covering decision note exists; got {stdout!r}"
    )


# ---------------------------------------------------------------------------
# Additional coverage: malformed stdin echoes unchanged, exit 0
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_pre_compact_malformed_echoes_stdin(
    isolated_plugin_and_vault: dict[str, Any],
) -> None:
    """Malformed stdin is echoed unchanged with exit 0 (advisory only)."""
    raw = "{not valid json"
    rc, stdout, stderr = _run_hook(raw, env=isolated_plugin_and_vault["env"])
    assert rc == 0, f"expected exit 0 for malformed stdin, got {rc}: {stderr}"
    assert stdout == raw, (
        f"expected echoed stdin; got {stdout!r}; "
        "the hook must not raise on malformed input"
    )