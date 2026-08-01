"""P6.3 — RED contract tests for the PostToolUse:Write lifecycle hook.

Per ``task-P6.1-brief.md``, the new ``hooks/post_write_lifecycle.py``
reads stdin JSON describing a Write tool call and emits a
``hookSpecificOutput.additionalContext`` reminder so the operator's
skill prose runs ``obsidian-suite:lifecycle`` and ``obsidian-suite:link``
in response. The hook itself does NOT classify or link — it surfaces
``classification_invoked: true`` and ``link_invoked: true`` in the
``lifecycle_event`` payload.

Each fixture under ``tests/fixtures/hook_input/post_write_lifecycle_*.json``
corresponds to exactly one test. The contract test loads the fixture,
substitutes the ``${VAULT}`` placeholder against the test's
``tmp_path`` vault root, runs the hook as a subprocess, and asserts
on the structured response.

Hard rules pinned by the brief:

- Path placeholders are substituted at load time with the absolute
  path of the test's ``tmp_path`` vault root. This keeps the fixtures
  stable while still letting the hook see a real, configurable path.
- On a successful Write with valid frontmatter, the hook emits
  ``hookSpecificOutput.additionalContext`` with ``diagnostic_code:
  "OSL-001"``, ``classification_invoked: true``, and
  ``link_invoked: true``.
- On a failed Write (``tool_response.success is False``) or malformed
  stdin, the hook echoes stdin and exits 0 (advisory only).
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
HOOK_SCRIPT: Path = REPO_ROOT / "hooks" / "post_write_lifecycle.py"
FIXTURES_DIR: Path = REPO_ROOT / "tests" / "fixtures" / "hook_input"

#: Diagnostic code owned by the post_write_lifecycle hook (P6).
OSL_001: str = "OSL-001"

#: Placeholder substituted at load time with the absolute vault path.
VAULT_PLACEHOLDER: str = "${VAULT}"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _load_fixture(name: str, vault_str: str) -> dict[str, Any]:
    """Load a fixture and substitute the vault placeholder."""
    raw = (FIXTURES_DIR / f"{name}.json").read_text(encoding="utf-8")
    raw = raw.replace(VAULT_PLACEHOLDER, vault_str)
    return json.loads(raw)


def _run_hook(
    payload: str | dict[str, Any],
    *,
    env: dict[str, str],
    timeout: int = 15,
) -> tuple[int, str, str]:
    """Run ``hooks/post_write_lifecycle.py`` as a subprocess."""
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
def vault_env(tmp_path: Path) -> dict[str, Any]:
    """Configure the test vault root and return the env to inject.

    Sets ``OBSIDIAN_VAULT_ROOT`` (the contract var the post-write hook
    reads) on top of the inherited environment so the test can drive
    the ``configure_vault_root`` round-trip inside ``main``.
    """
    vault = tmp_path / "vault"
    vault.mkdir()
    vault_str = str(vault).replace("\\", "/")
    env = os.environ.copy()
    env["OBSIDIAN_VAULT_ROOT"] = vault_str
    return {"vault": vault, "vault_str": vault_str, "env": env}


@pytest.fixture
def non_vault_path_env(tmp_path: Path) -> dict[str, Any]:
    """Env where ``OBSIDIAN_VAULT_ROOT`` points to one directory and
    the Write's ``file_path`` lives in a SIBLING directory.

    This is the C-2 scope scenario: a successful Write outside the
    vault root must NOT trigger the lifecycle reminder, even when
    ``tool_response.success`` is True and the frontmatter parses
    cleanly. The hook should echo stdin (advisory only).
    """
    vault = tmp_path / "vault"
    vault.mkdir()
    other = tmp_path / "elsewhere"
    other.mkdir()
    file_path = other / "outside-note.md"
    env = os.environ.copy()
    env["OBSIDIAN_VAULT_ROOT"] = str(vault).replace("\\", "/")
    return {
        "vault": vault,
        "file_path": file_path,
        "file_path_str": str(file_path).replace("\\", "/"),
        "env": env,
    }


# ---------------------------------------------------------------------------
# 1. post_write_lifecycle_success — emit additionalContext (vault path)
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_post_write_lifecycle_success_emits_additional_context(
    vault_env: dict[str, Any],
) -> None:
    """A successful Write with parseable frontmatter emits
    ``hookSpecificOutput.additionalContext`` containing the lifecycle
    + link reminder. Diagnostic code: OSL-001.

    The path is inside the configured vault root
    (``OBSIDIAN_VAULT_ROOT``) so ``canonical_path.classify`` returns
    ``VAULT_FORMAL`` — only then does the reminder fire.
    """
    fixture = _load_fixture("post_write_lifecycle_success", vault_env["vault_str"])
    rc, stdout, stderr = _run_hook(fixture, env=vault_env["env"])
    assert rc == 0, f"unexpected exit code: rc={rc} stderr={stderr}"
    out = json.loads(stdout)
    hook_out = out["hookSpecificOutput"]
    assert hook_out["hookEventName"] == "PostToolUse"
    assert "additionalContext" in hook_out
    event = hook_out["lifecycle_event"]
    assert event["event"] == "post_write_lifecycle"
    assert event["diagnostic_code"] == OSL_001
    assert event["classification_invoked"] is True
    assert event["link_invoked"] is True
    assert event["ticket_id"] == "tkt-test-ticket-id"
    assert event["note_path"].endswith("2026-07-31-test-note.md")
    summary = event["frontmatter_summary"]
    assert summary["title"] == "Post Write Test"
    assert summary["status"] == "draft"
    assert summary["okm"] == "dated"
    assert summary["tags"] == ["post-write", "test"]


# ---------------------------------------------------------------------------
# 2. post_write_lifecycle_failure — echo stdin, exit 0
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_post_write_lifecycle_failure_echoes_stdin(
    vault_env: dict[str, Any],
) -> None:
    """A Write whose ``tool_response.success`` is False does NOT emit
    additionalContext. The hook echoes the stdin payload unchanged and
    exits 0 (advisory only)."""
    fixture = _load_fixture("post_write_lifecycle_failure", vault_env["vault_str"])
    raw_in = json.dumps(fixture)
    rc, stdout, stderr = _run_hook(raw_in, env=vault_env["env"])
    assert rc == 0, f"expected exit 0 for failed Write, got {rc}: {stderr}"
    assert stdout == raw_in, (
        f"expected echoed stdin; got stdout={stdout!r}; "
        "hook should not surface additionalContext on tool_response.success=False"
    )


# ---------------------------------------------------------------------------
# 3. C-2 fix: non-vault Write must echo stdin, exit 0
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_post_write_lifecycle_non_vault_path_echoes_stdin(
    non_vault_path_env: dict[str, Any],
) -> None:
    """Per C-2 fix (round 1/5): a Write OUTSIDE the configured vault
    root must echo stdin unchanged and NOT emit additionalContext.

    Before the fix the hook fired on every successful Write regardless
    of path, polluting non-vault writes (readme files in the plugin
    repo, code editor scratch buffers, ...) with a misleading
    lifecycle/link prompt. Now ``canonical_path.classify`` is consulted
    against ``OBSIDIAN_VAULT_ROOT`` and only ``VAULT_FORMAL`` /
    ``VAULT_ARTIFACT`` paths trigger the reminder.
    """
    payload = {
        "tool_name": "Write",
        "tool_input": {
            "file_path": non_vault_path_env["file_path_str"],
            "content": (
                "---\n"
                "title: Non Vault Test\n"
                "created: 2026-07-31\n"
                "status: draft\n"
                "okm: dated\n"
                "tags: [scope, c2]\n"
                "source: conversation\n"
                "---\n\n"
                "Outside the vault root; reminder must NOT fire.\n"
            ),
        },
        "tool_response": {"success": True},
        "obsidian_suite": {"ticket_id": "tkt-non-vault"},
    }
    raw_in = json.dumps(payload)
    rc, stdout, stderr = _run_hook(raw_in, env=non_vault_path_env["env"])
    assert rc == 0, f"expected exit 0 for non-vault Write, got {rc}: stderr={stderr}"
    assert stdout == raw_in, (
        "non-vault Write must echo stdin unchanged per C-2 fix; "
        f"got stdout={stdout!r}; the hook should NOT emit "
        "additionalContext when the path classifies as NON_VAULT."
    )
    # Belt-and-braces: the structured JSON form must not contain the
    # ``hookSpecificOutput.additionalContext`` shape — a bare echo means
    # the reminder never fired.
    if stdout.strip().startswith("{"):
        try:
            out = json.loads(stdout)
        except json.JSONDecodeError:
            out = {}
        assert (
            "hookSpecificOutput" not in out
        ), f"non-vault path must not emit hookSpecificOutput; got: {out}"


# ---------------------------------------------------------------------------
# Additional coverage: malformed stdin echoes unchanged, exit 0
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_post_write_lifecycle_malformed_echoes_stdin(
    vault_env: dict[str, Any],
) -> None:
    """A malformed (non-JSON) stdin is echoed unchanged and exits 0.
    The post-tool-use hook never blocks."""
    raw = "{not valid json at all"
    rc, stdout, stderr = _run_hook(raw, env=vault_env["env"])
    assert rc == 0, f"expected exit 0 for malformed stdin, got {rc}: {stderr}"
    assert stdout == raw, f"expected echoed stdin; got {stdout!r}"


@pytest.mark.contract
def test_post_write_lifecycle_missing_file_path_echoes_stdin(
    vault_env: dict[str, Any],
) -> None:
    """A successful Write whose ``tool_input.file_path`` is missing
    echoes stdin and exits 0."""
    fixture = {
        "tool_name": "Write",
        "tool_input": {"content": "no path here"},
        "tool_response": {"success": True},
    }
    raw_in = json.dumps(fixture)
    rc, stdout, stderr = _run_hook(raw_in, env=vault_env["env"])
    assert rc == 0, f"unexpected exit code: rc={rc} stderr={stderr}"
    assert stdout == raw_in, f"expected echoed stdin when file_path is missing; got {stdout!r}"
