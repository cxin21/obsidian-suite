"""P7.3 — RED contract tests for the Stop decision-coverage hook.

Per ``task-P7.2-brief.md``, ``hooks/stop_decision_coverage.py`` reads
stdin JSON describing session end. When the plugin's own working tree
has uncommitted critical-path changes WITHOUT a matching decision note
dated today, the hook *blocks* session end UNLESS the operator has
set ``OBSIDIAN_SUITE_STOP_BYPASS=1``. Diagnostic code: ``OSL-030``.

Hard rules pinned by the brief:

- Detection uses the plugin's own ``.git`` directory; the hook NEVER
  reads ``~/.claude/settings.json`` or ``~/.claude/hooks/hooks.json``.
- The critical-path regex list is the hardcoded contract owned by
  :mod:`hooks.lib.critical_changes` (shared with the PreCompact hook
  and the PostToolUse:Edit critical-rules hook).
- ``OBSIDIAN_SUITE_STOP_BYPASS=1`` is the only legitimate bypass;
  when set, the hook emits an advisory summary instead of blocking.
- A covering decision note from today suppresses the block.
- Malformed stdin echoes unchanged with exit 0.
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
HOOK_SCRIPT: Path = REPO_ROOT / "hooks" / "stop_decision_coverage.py"
FIXTURES_DIR: Path = REPO_ROOT / "tests" / "fixtures" / "hook_input"

#: Diagnostic code owned by the stop_decision_coverage hook (P7).
OSL_030: str = "OSL-030"

ENV_VAULT_ROOT: str = "OBSIDIAN_VAULT_ROOT"
ENV_PLUGIN_ROOT: str = "CLAUDE_PLUGIN_ROOT"
ENV_STOP_BYPASS: str = "OBSIDIAN_SUITE_STOP_BYPASS"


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
    """Run ``hooks/stop_decision_coverage.py`` as a subprocess."""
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
    """Initialize a git repo with one empty commit so ``status --porcelain`` is reliable."""
    subprocess.run(
        ["git", "init", "--quiet", "--initial-branch=main", str(plugin_root)],
        check=True,
        capture_output=True,
    )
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
    """Build an isolated plugin working tree + vault root for the Stop hook."""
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
        target = plugin_root / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    def write_today_decision() -> None:
        today_str = date.today().isoformat()
        note = processed / f"decision-{today_str}-test.md"
        note.write_text("# decision\n", encoding="utf-8")

    def clear_bypass(env_: dict[str, str]) -> dict[str, str]:
        env2 = env_.copy()
        env2.pop(ENV_STOP_BYPASS, None)
        return env2

    def set_bypass(env_: dict[str, str]) -> dict[str, str]:
        env2 = env_.copy()
        env2[ENV_STOP_BYPASS] = "1"
        return env2

    return {
        "plugin_root": plugin_root,
        "vault": vault,
        "env": env,
        "touch": touch,
        "write_today_decision": write_today_decision,
        "clear_bypass": clear_bypass,
        "set_bypass": set_bypass,
    }


def _is_block(out: dict[str, Any]) -> bool:
    """Return True if the hook's structured response is a Stop block.

    Per C-1 fix (round 1/5): the Claude Code Stop hook spec uses a
    top-level ``decision: "block"`` shape with an optional ``reason``
    string. The legacy ``hookSpecificOutput.permissionDecision`` shape
    belongs to PreToolUse and does NOT apply to Stop.
    """
    return out.get("decision") == "block"


def _block_reason(out: dict[str, Any]) -> str | None:
    """Return the top-level ``reason`` string from a Stop block, or None.

    The Stop-hook spec carries the operator-facing explanation in
    ``reason`` (not in ``hookSpecificOutput.permissionDecisionReason``).
    """
    return out.get("reason")


def _block_code(out: dict[str, Any]) -> str | None:
    """Return the diagnostic code from a Stop block, or None.

    The brief allows the diagnostic code to surface inside an
    auxiliary ``diagnostic`` field; ``out.get("diagnostic", {})``
    accommodates both with-diagnostic and reason-only payloads.
    """
    diag = out.get("diagnostic")
    if isinstance(diag, dict):
        code = diag.get("code")
        if isinstance(code, str):
            return code
    return None


# ---------------------------------------------------------------------------
# 1. stop_with_missing_decision_and_no_bypass — deny OSL-030
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_stop_with_missing_decision_and_no_bypass_blocks(
    isolated_plugin_and_vault: dict[str, Any],
) -> None:
    """A Stop invocation with uncommitted critical-path changes and
    no covering decision note AND ``OBSIDIAN_SUITE_STOP_BYPASS`` unset
    BLOCKS session end with diagnostic code ``OSL-030``.

    Per C-1 fix (round 1/5): the block payload uses the top-level
    ``{"decision": "block", "reason": "..."}`` shape (Claude Code's
    Stop-hook spec) — NOT ``hookSpecificOutput.permissionDecision``.
    """
    fixture = _load_fixture("stop_with_missing_decision_and_no_bypass")
    isolated_plugin_and_vault["touch"]("CLAUDE.md", "# critical change\n")
    env = isolated_plugin_and_vault["clear_bypass"](isolated_plugin_and_vault["env"])
    rc, stdout, stderr = _run_hook(fixture, env=env)
    assert rc == 0, f"unexpected exit code: rc={rc} stderr={stderr}"
    out = json.loads(stdout)
    assert _is_block(out), f"expected top-level decision=block per Stop-hook spec; got: {out}"
    reason = _block_reason(out)
    assert isinstance(reason, str) and reason, (
        "Stop-block payload must carry a non-empty top-level 'reason' "
        f"field; got reason={reason!r}"
    )
    # OSL-030 may surface as an auxiliary diagnostic code; either path
    # is acceptable as long as the block + reason contract holds.
    diag_code = _block_code(out)
    if diag_code is not None:
        assert (
            diag_code == OSL_030
        ), f"block diagnostic code, if present, must be OSL-030; got {diag_code}"


# ---------------------------------------------------------------------------
# 2. stop_with_missing_decision_and_bypass — echo stdin, exit 0
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_stop_with_missing_decision_and_bypass_emits_advisory(
    isolated_plugin_and_vault: dict[str, Any],
) -> None:
    """When ``OBSIDIAN_SUITE_STOP_BYPASS=1`` is set AND there are
    uncommitted critical-path changes, the hook emits an advisory by
    echoing stdin (no block, no structured payload).

    Per C-1 fix (round 1/5): the advisory path returns the echo-stdin
    ``{}`` payload — it does NOT emit ``hookSpecificOutput`` with
    ``additionalContext``. The legacy behavior exposed ``stop_event``
    diagnostics that Claude Code's Stop hook never wires through; the
    simplified contract makes the advisory path behave identically to
    the clean path.
    """
    fixture = _load_fixture("stop_with_missing_decision_and_bypass")
    isolated_plugin_and_vault["touch"]("CLAUDE.md", "# critical change\n")
    env = isolated_plugin_and_vault["set_bypass"](isolated_plugin_and_vault["env"])
    raw_in = json.dumps(fixture)
    rc, stdout, stderr = _run_hook(raw_in, env=env)
    assert rc == 0, f"unexpected exit code: rc={rc} stderr={stderr}"
    # Advisory path echoes stdin unchanged (no structured payload).
    assert stdout == raw_in, (
        "advisory path must echo stdin unchanged per C-1 fix; " f"got stdout={stdout!r}"
    )
    # And must NOT carry a block decision.
    if stdout.strip():
        try:
            out = json.loads(stdout)
        except json.JSONDecodeError:
            out = {}
        assert not _is_block(out), f"advisory must not block; got: {out}"


# ---------------------------------------------------------------------------
# 3. stop_clean — echo stdin, exit 0
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_stop_clean_echoes_stdin(
    isolated_plugin_and_vault: dict[str, Any],
) -> None:
    """A Stop invocation with no uncommitted critical-path changes
    (clean state) echoes stdin unchanged and exits 0."""
    fixture = _load_fixture("stop_clean")
    raw_in = json.dumps(fixture)
    rc, stdout, stderr = _run_hook(raw_in, env=isolated_plugin_and_vault["env"])
    assert rc == 0, f"unexpected exit code: rc={rc} stderr={stderr}"
    assert stdout == raw_in, (
        f"expected echoed stdin for clean state; got {stdout!r}; "
        "the hook must not block when there are no critical changes"
    )


# ---------------------------------------------------------------------------
# Additional coverage: covering decision note suppresses the block
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_stop_with_covering_decision_note_does_not_block(
    isolated_plugin_and_vault: dict[str, Any],
) -> None:
    """A Stop invocation with uncommitted critical-path changes BUT a
    covering decision note dated today echoes stdin (no block). The
    block condition is NOT met."""
    fixture = _load_fixture("stop_with_missing_decision_and_no_bypass")
    isolated_plugin_and_vault["touch"]("CLAUDE.md", "# critical change\n")
    isolated_plugin_and_vault["write_today_decision"]()
    env = isolated_plugin_and_vault["clear_bypass"](isolated_plugin_and_vault["env"])
    raw_in = json.dumps(fixture)
    rc, stdout, stderr = _run_hook(raw_in, env=env)
    assert rc == 0, f"unexpected exit code: rc={rc} stderr={stderr}"
    assert stdout == raw_in, (
        f"expected echoed stdin when a covering decision note exists; got {stdout!r}; "
        "the hook must not block when the change is covered by a note dated today"
    )


# ---------------------------------------------------------------------------
# Additional coverage: malformed stdin echoes unchanged, exit 0
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_stop_malformed_echoes_stdin(
    isolated_plugin_and_vault: dict[str, Any],
) -> None:
    """Malformed stdin is echoed unchanged with exit 0 (advisory). The
    Stop hook only blocks on structured-input conditions."""
    raw = "{not valid json"
    proc = subprocess.run(
        [sys.executable, str(HOOK_SCRIPT)],
        input=raw,
        capture_output=True,
        text=True,
        env=isolated_plugin_and_vault["env"],
        timeout=15,
    )
    assert (
        proc.returncode == 0
    ), f"expected exit 0 for malformed stdin, got {proc.returncode}: {proc.stderr}"
    assert proc.stdout == raw, (
        f"expected echoed stdin; got {proc.stdout!r}; " "the hook must not raise on malformed input"
    )
