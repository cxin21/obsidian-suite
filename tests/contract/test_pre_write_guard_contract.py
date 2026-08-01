"""P5.1 — RED contract tests for the strict PreToolUse guard.

Per ``task-P5.1-brief.md`` and ``task-P5.2-brief.md``, the new
``hooks/pre_write_guard.py`` is a single entry point that covers both
``Write`` and ``Edit``. It reads stdin JSON, classifies the path, and
either echoes stdin (allow) or emits a structured
``hookSpecificOutput`` JSON with a deny decision and a diagnostic
code (one of ``OSW-004``, ``OSW-102..OSW-106``, ``OSW-301..OSW-303``,
``OSW-401``, ``OSW-402``).

Each fixture under ``tests/fixtures/hook_input/pre_write_guard_*.json``
corresponds to exactly one test. The contract test loads the fixture,
performs any setup the scenario needs (issuing a ticket, writing a
source file, monkey-patching the clock), invokes the hook as a
subprocess, and asserts on the structured response.

Hard rules pinned by the brief:

- Path placeholders in the fixtures (``${VAULT}``,
  ``${VAULT_WINDOWS}``, ``${VAULT_LOWERCASE}``) are substituted at
  load time with the absolute path of the test's ``tmp_path`` vault
  root. This keeps the fixtures stable while still letting the hook
  see a real, configurable vault root.
- For every Edit scenario the source file MUST exist on disk so the
  hook can rehash it. The contract test writes the file before
  invoking the hook.
- For scenarios that present a valid ticket, the test mints a fresh
  ticket via :mod:`hooks.lib.ticket_store` against the same
  ``tmp_path`` ticket-store directory that the hook will read. The
  on-disk ticket id is patched into the fixture's
  ``obsidian_suite.ticket_id`` field before the hook runs.
- For the "expired" scenario, the contract test monkey-patches the
  ticket store's ``_now`` to a time 10 minutes in the past so the
  freshly issued ticket is already past its 30-second TTL.
- For the "consumed" scenario, the contract test issues the ticket
  and consumes it once before the hook runs.
- For the "bypass" scenario, the test sets ``OBSIDIAN_BYPASS_SKILL=1``
  in the subprocess environment.
- For the "windows backslash" and "windows case difference"
  scenarios, the path placeholders are substituted with backslashes
  or lowercased variants of the actual vault root so the hook has to
  apply its Windows-aware normalization.
- ``OBSIDIAN_VAULT_ROOT`` and ``OBSIDIAN_TICKET_STATE`` env vars
  configure the hook's view of the vault and ticket store. Tests
  point them at the same ``tmp_path`` so the hook sees the test's
  freshly-issued ticket.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

# Public surface that the contract test depends on (P1/P2/P3 deliverables).
from hooks.lib.canonical_path import normalize
from hooks.lib.ticket_store import (
    TicketRequest,
)
from hooks.lib.ticket_store import (
    configure as configure_ticket_store,
)
from hooks.lib.ticket_store import (
    issue as ticket_issue,
)

# ---------------------------------------------------------------------------
# Constants pinned by the brief
# ---------------------------------------------------------------------------

REPO_ROOT: Path = Path(__file__).resolve().parents[2]
HOOK_SCRIPT: Path = REPO_ROOT / "hooks" / "pre_write_guard.py"
FIXTURES_DIR: Path = REPO_ROOT / "tests" / "fixtures" / "hook_input"

#: Diagnostic codes owned by the PreToolUse guard (P5).
OSW_004: str = "OSW-004"  # body-only okm:
OSW_102: str = "OSW-102"  # ticket expired
OSW_103: str = "OSW-103"  # ticket consumed
OSW_105: str = "OSW-105"  # hash mismatch
OSW_106: str = "OSW-106"  # kind mismatch
OSW_301: str = "OSW-301"  # vault write without a ticket
OSW_302: str = "OSW-302"  # path traversal / symlink escape
OSW_303: str = "OSW-303"  # unable to determine containment
OSW_401: str = "OSW-401"  # source file changed (source_sha256 mismatch)
OSW_402: str = "OSW-402"  # patch payload mismatch (patch_sha256 mismatch)

#: Placeholder substituted at load time with the absolute vault path.
VAULT_PLACEHOLDER: str = "${VAULT}"
WINDOWS_PLACEHOLDER: str = "${VAULT_WINDOWS}"
LOWERCASE_PLACEHOLDER: str = "${VAULT_LOWERCASE}"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _sha256(text: str) -> str:
    """Return the SHA-256 hex digest of ``text`` (UTF-8 encoded)."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _patch_sha256(old: str, new: str) -> str:
    """Hash an Edit patch payload ``old\\0new`` per the brief."""
    return _sha256(f"{old}\x00{new}")


def _load_fixture(name: str, env: dict[str, Any]) -> dict[str, Any]:
    """Load a fixture and substitute the path placeholders.

    ``${VAULT}`` is replaced with the absolute vault path. On Windows
    the result is forward-slashed; ``${VAULT_WINDOWS}`` is replaced
    with the same path but back-slashed (so the hook must apply its
    Windows-aware normalization). ``${VAULT_LOWERCASE}`` is replaced
    with a case-folded variant so the case-insensitive comparison
    fires on Windows.
    """
    raw = (FIXTURES_DIR / f"{name}.json").read_text(encoding="utf-8")
    raw = raw.replace(VAULT_PLACEHOLDER, env["vault_str"])
    raw = raw.replace(WINDOWS_PLACEHOLDER, env["vault_windows"])
    raw = raw.replace(LOWERCASE_PLACEHOLDER, env["vault_lowercase"])
    return json.loads(raw)


def _run_hook(
    payload: str | dict[str, Any],
    *,
    env: dict[str, str],
    timeout: int = 15,
) -> tuple[int, str, str]:
    """Run ``hooks/pre_write_guard.py`` as a subprocess and return ``(rc, stdout, stderr)``."""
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


def _is_deny(out: dict[str, Any]) -> bool:
    """Return True if the hook's structured response is a deny."""
    return out.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"


def _deny_code(out: dict[str, Any]) -> str | None:
    """Return the diagnostic code from a deny response, or None."""
    return out.get("hookSpecificOutput", {}).get("diagnostic", {}).get("code")


@pytest.fixture
def hook_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Configure the hook's view of the vault and ticket store.

    Yields a dict with ``vault`` (Path), ``tickets`` (Path), ``vault_str``
    (forward-slashed absolute path), ``vault_windows`` (back-slashed),
    ``vault_lowercase`` (case-folded for Windows) and ``env`` (a
    copy of ``os.environ`` with the two new vars prepended).
    """
    vault = tmp_path / "vault"
    vault.mkdir()
    tickets = tmp_path / "tickets"
    tickets.mkdir()
    vault_str = str(vault).replace("\\", "/")
    # On Windows, casefold() lower-cases the drive letter and folder name
    # so the case-difference scenario actually differs. On POSIX this is
    # a no-op so the case scenario collapses to a plain "vault" path.
    vault_lowercase = vault_str.casefold() if sys.platform == "win32" else vault_str
    vault_windows = str(vault).replace("/", "\\")
    env = os.environ.copy()
    env["OBSIDIAN_VAULT_ROOT"] = str(vault)
    env["OBSIDIAN_TICKET_STATE"] = str(tickets)
    return {
        "vault": vault,
        "tickets": tickets,
        "vault_str": vault_str,
        "vault_windows": vault_windows,
        "vault_lowercase": vault_lowercase,
        "env": env,
    }


def _issue_create_ticket(
    *,
    tickets_dir: Path,
    canonical_target: str,
    content_sha256: str,
    kind: str,
) -> str:
    """Issue a CREATE ticket; return the on-disk ticket id."""
    configure_ticket_store(tickets_dir)
    req = TicketRequest(
        canonical_target=normalize(canonical_target),
        operation="create",
        content_sha256=content_sha256,
        source_sha256=None,
        patch_sha256=None,
        kind=kind,  # type: ignore[arg-type]
    )
    return ticket_issue(req).id


def _issue_update_ticket(
    *,
    tickets_dir: Path,
    canonical_target: str,
    content_sha256: str,
    source_sha256: str,
    patch_sha256: str,
    kind: str,
) -> str:
    """Issue an UPDATE ticket; return the on-disk ticket id."""
    configure_ticket_store(tickets_dir)
    req = TicketRequest(
        canonical_target=normalize(canonical_target),
        operation="update",
        content_sha256=content_sha256,
        source_sha256=source_sha256,
        patch_sha256=patch_sha256,
        kind=kind,  # type: ignore[arg-type]
    )
    return ticket_issue(req).id


# ---------------------------------------------------------------------------
# 1. formal_with_valid_ticket — allow create (echo stdin)
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_formal_with_valid_ticket_is_allowed(hook_env: dict[str, Any]) -> None:
    """A formal-note Write accompanied by a valid create ticket is allowed."""
    fixture = _load_fixture(
        "pre_write_guard_formal_with_valid_ticket",
        env=hook_env,
    )
    content = fixture["tool_input"]["content"]
    canonical_target = str(Path(hook_env["vault"]) / "00-Inbox/unprocessed/2026-07-31-test.md")
    ticket_id = _issue_create_ticket(
        tickets_dir=hook_env["tickets"],
        canonical_target=canonical_target,
        content_sha256=_sha256(content),
        kind="formal",
    )
    fixture["obsidian_suite"]["ticket_id"] = ticket_id
    fixture["obsidian_suite"]["presented_sha256"] = _sha256(content)

    rc, stdout, stderr = _run_hook(fixture, env=hook_env["env"])
    assert rc in (0, 2), f"unexpected exit code: rc={rc} stderr={stderr}"
    if stdout.strip():
        out = json.loads(stdout)
        assert not _is_deny(out), f"expected allow, got deny: {out}"


# ---------------------------------------------------------------------------
# 2. formal_without_ticket — deny OSW-301
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_formal_without_ticket_is_denied(hook_env: dict[str, Any]) -> None:
    """A vault formal-note Write without any ticket is denied OSW-301."""
    fixture = _load_fixture("pre_write_guard_formal_without_ticket", env=hook_env)
    rc, stdout, stderr = _run_hook(fixture, env=hook_env["env"])
    assert rc in (0, 2), f"unexpected exit code: rc={rc} stderr={stderr}"
    out = json.loads(stdout)
    assert _is_deny(out), f"expected deny, got: {out}"
    assert _deny_code(out) == OSW_301


# ---------------------------------------------------------------------------
# 3. edit_with_valid_update_ticket — allow when source and patch match
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_edit_with_valid_update_ticket_is_allowed(hook_env: dict[str, Any]) -> None:
    """An Edit with a valid update ticket is allowed when hashes match."""
    fixture = _load_fixture("pre_write_guard_edit_with_valid_update_ticket", env=hook_env)
    file_path = Path(fixture["tool_input"]["file_path"])
    old_string = fixture["tool_input"]["old_string"]
    new_string = fixture["tool_input"]["new_string"]

    # Pre-create the source file with the OLD content; the hook must
    # rehash this on disk and compare to the ticket.
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text("old line\n", encoding="utf-8")
    source_sha = _sha256("old line\n")
    patch_sha = _patch_sha256(old_string, new_string)

    canonical_target = str(file_path)
    ticket_id = _issue_update_ticket(
        tickets_dir=hook_env["tickets"],
        canonical_target=canonical_target,
        content_sha256="ignored-for-update",
        source_sha256=source_sha,
        patch_sha256=patch_sha,
        kind="formal",
    )
    fixture["obsidian_suite"]["ticket_id"] = ticket_id
    fixture["obsidian_suite"]["presented_source_sha256"] = source_sha
    fixture["obsidian_suite"]["presented_patch_sha256"] = patch_sha

    rc, stdout, stderr = _run_hook(fixture, env=hook_env["env"])
    assert rc in (0, 2), f"unexpected exit code: rc={rc} stderr={stderr}"
    if stdout.strip():
        out = json.loads(stdout)
        assert not _is_deny(out), f"expected allow, got deny: {out}"


# ---------------------------------------------------------------------------
# 4. edit_without_ticket — deny OSW-301
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_edit_without_ticket_is_denied(hook_env: dict[str, Any]) -> None:
    """A vault Edit without any ticket is denied OSW-301."""
    fixture = _load_fixture("pre_write_guard_edit_without_ticket", env=hook_env)
    # Pre-create the source file (the hook will try to read it).
    file_path = Path(fixture["tool_input"]["file_path"])
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text("foo", encoding="utf-8")

    rc, stdout, stderr = _run_hook(fixture, env=hook_env["env"])
    assert rc in (0, 2), f"unexpected exit code: rc={rc} stderr={stderr}"
    out = json.loads(stdout)
    assert _is_deny(out), f"expected deny, got: {out}"
    assert _deny_code(out) == OSW_301


# ---------------------------------------------------------------------------
# 5. edit_source_changed — deny OSW-401
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_edit_source_changed_is_denied(hook_env: dict[str, Any]) -> None:
    """If the source file on disk has been mutated since the ticket
    was issued (i.e. its sha256 no longer matches the ticket's
    ``source_sha256``), the hook denies with OSW-401."""
    fixture = _load_fixture("pre_write_guard_edit_source_changed", env=hook_env)
    file_path = Path(fixture["tool_input"]["file_path"])
    old_string = fixture["tool_input"]["old_string"]
    new_string = fixture["tool_input"]["new_string"]

    # The source file on disk is the *CHANGED* version; the ticket
    # was issued against a different snapshot.
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text("changed content", encoding="utf-8")
    issued_source_sha = _sha256("old line\n")  # the original snapshot
    actual_source_sha = _sha256("changed content")
    assert issued_source_sha != actual_source_sha  # sanity

    patch_sha = _patch_sha256(old_string, new_string)
    canonical_target = str(file_path)
    ticket_id = _issue_update_ticket(
        tickets_dir=hook_env["tickets"],
        canonical_target=canonical_target,
        content_sha256="ignored",
        source_sha256=issued_source_sha,
        patch_sha256=patch_sha,
        kind="formal",
    )
    fixture["obsidian_suite"]["ticket_id"] = ticket_id
    fixture["obsidian_suite"]["presented_source_sha256"] = issued_source_sha
    fixture["obsidian_suite"]["presented_patch_sha256"] = patch_sha

    rc, stdout, stderr = _run_hook(fixture, env=hook_env["env"])
    assert rc in (0, 2), f"unexpected exit code: rc={rc} stderr={stderr}"
    out = json.loads(stdout)
    assert _is_deny(out), f"expected deny, got: {out}"
    assert _deny_code(out) == OSW_401


# ---------------------------------------------------------------------------
# 6. edit_patch_mismatch — deny OSW-402
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_edit_patch_mismatch_is_denied(hook_env: dict[str, Any]) -> None:
    """If the Edit payload's old_string/new_string produces a different
    patch_sha256 than the ticket records, the hook denies with
    OSW-402. The source file on disk still matches the ticket's
    source_sha256 — only the patch payload is wrong."""
    fixture = _load_fixture("pre_write_guard_edit_patch_mismatch", env=hook_env)
    file_path = Path(fixture["tool_input"]["file_path"])

    # Source file matches the ticket's source_sha256, so the hook
    # will proceed to the patch check.
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text("original content", encoding="utf-8")
    source_sha = _sha256("original content")

    # The patch payload in the Edit is "patch-old-different" /
    # "patch-new-different" — the ticket was issued for a different
    # patch, so the patch_sha256 will not match.
    presented_patch_sha = _patch_sha256(
        fixture["tool_input"]["old_string"],
        fixture["tool_input"]["new_string"],
    )
    issued_patch_sha = _patch_sha256("issued-old", "issued-new")
    assert presented_patch_sha != issued_patch_sha  # sanity

    canonical_target = str(file_path)
    ticket_id = _issue_update_ticket(
        tickets_dir=hook_env["tickets"],
        canonical_target=canonical_target,
        content_sha256="ignored",
        source_sha256=source_sha,
        patch_sha256=issued_patch_sha,
        kind="formal",
    )
    fixture["obsidian_suite"]["ticket_id"] = ticket_id
    fixture["obsidian_suite"]["presented_source_sha256"] = source_sha
    fixture["obsidian_suite"]["presented_patch_sha256"] = presented_patch_sha

    rc, stdout, stderr = _run_hook(fixture, env=hook_env["env"])
    assert rc in (0, 2), f"unexpected exit code: rc={rc} stderr={stderr}"
    out = json.loads(stdout)
    assert _is_deny(out), f"expected deny, got: {out}"
    assert _deny_code(out) == OSW_402


# ---------------------------------------------------------------------------
# 7. formal_expired_ticket — deny OSW-102
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_formal_expired_ticket_is_denied(
    hook_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ticket whose ``expires_at`` is in the past is denied OSW-102.

    The contract test issues a ticket under a clock that is 10
    minutes in the past, then runs the hook under the same clock.
    """
    # Move the ticket store's clock back by 10 minutes; tickets
    # minted now will already be past their 30-second TTL.
    from hooks.lib import ticket_store as ts

    past = datetime.now(timezone.utc) - timedelta(minutes=10)
    monkeypatch.setattr(ts, "_now", lambda: past)

    fixture = _load_fixture("pre_write_guard_formal_expired_ticket", env=hook_env)
    content = fixture["tool_input"]["content"]
    canonical_target = str(Path(hook_env["vault"]) / "00-Inbox/unprocessed/2026-07-31-expired.md")
    ticket_id = _issue_create_ticket(
        tickets_dir=hook_env["tickets"],
        canonical_target=canonical_target,
        content_sha256=_sha256(content),
        kind="formal",
    )
    fixture["obsidian_suite"]["ticket_id"] = ticket_id
    fixture["obsidian_suite"]["presented_sha256"] = _sha256(content)

    rc, stdout, stderr = _run_hook(fixture, env=hook_env["env"])
    assert rc in (0, 2), f"unexpected exit code: rc={rc} stderr={stderr}"
    out = json.loads(stdout)
    assert _is_deny(out), f"expected deny, got: {out}"
    assert _deny_code(out) == OSW_102


# ---------------------------------------------------------------------------
# 8. formal_consumed_ticket — deny OSW-103
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_formal_consumed_ticket_is_denied(hook_env: dict[str, Any]) -> None:
    """A ticket that has already been consumed is denied OSW-103.

    The contract test issues a ticket and then writes a
    ``{id}.consumed`` marker file directly. The hook's :func:`peek`
    surfaces the marker as ``OSW-103``. We do NOT call
    :func:`ticket_consume` from the test process because the
    on-disk ticket file is removed by the consume; the hook
    (running in a subprocess with a fresh in-memory ledger) would
    then see ``OSW-101`` instead of ``OSW-103``.
    """
    fixture = _load_fixture("pre_write_guard_formal_consumed_ticket", env=hook_env)
    content = fixture["tool_input"]["content"]
    canonical_target = str(Path(hook_env["vault"]) / "00-Inbox/unprocessed/2026-07-31-consumed.md")
    configure_ticket_store(hook_env["tickets"])
    req = TicketRequest(
        canonical_target=normalize(canonical_target),
        operation="create",
        content_sha256=_sha256(content),
        source_sha256=None,
        patch_sha256=None,
        kind="formal",
    )
    ticket = ticket_issue(req)
    # Write the .consumed marker directly (do NOT call ticket_consume;
    # that would delete the ticket file and the hook would then see
    # OSW-101). The marker's existence is what ticket_peek keys off
    # of for OSW-103.
    consumed_marker = hook_env["tickets"] / f"{ticket.id}.consumed"
    consumed_marker.write_text("retired\n", encoding="utf-8")

    fixture["obsidian_suite"]["ticket_id"] = ticket.id
    fixture["obsidian_suite"]["presented_sha256"] = _sha256(content)

    rc, stdout, stderr = _run_hook(fixture, env=hook_env["env"])
    assert rc in (0, 2), f"unexpected exit code: rc={rc} stderr={stderr}"
    out = json.loads(stdout)
    assert _is_deny(out), f"expected deny, got: {out}"
    assert _deny_code(out) == OSW_103


# ---------------------------------------------------------------------------
# 9. formal_hash_mismatch — deny OSW-105
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_formal_hash_mismatch_is_denied(hook_env: dict[str, Any]) -> None:
    """A ticket whose ``content_sha256`` does not match the presented
    content is denied OSW-105. The fixture already carries a wrong
    ``presented_sha256``; the test only has to issue a real ticket
    against the correct hash so the lookup succeeds and the hash
    comparison fails."""
    fixture = _load_fixture("pre_write_guard_formal_hash_mismatch", env=hook_env)
    content = fixture["tool_input"]["content"]
    canonical_target = str(Path(hook_env["vault"]) / "00-Inbox/unprocessed/2026-07-31-hashmm.md")
    ticket_id = _issue_create_ticket(
        tickets_dir=hook_env["tickets"],
        canonical_target=canonical_target,
        content_sha256=_sha256(content),  # ticket binds the REAL hash
        kind="formal",
    )
    fixture["obsidian_suite"]["ticket_id"] = ticket_id
    # presented_sha256 stays as the wrong "deadbeef..." from the fixture
    # so the comparison in the hook must fail.

    rc, stdout, stderr = _run_hook(fixture, env=hook_env["env"])
    assert rc in (0, 2), f"unexpected exit code: rc={rc} stderr={stderr}"
    out = json.loads(stdout)
    assert _is_deny(out), f"expected deny, got: {out}"
    assert _deny_code(out) == OSW_105


# ---------------------------------------------------------------------------
# 10. artifact_with_formal_ticket — deny OSW-106
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_artifact_with_formal_ticket_is_denied(hook_env: dict[str, Any]) -> None:
    """A formal-kind ticket presented for an artifact write is denied
    OSW-106 (kind mismatch). The test issues a formal ticket and
    presents it for an artifact target; the hook must reject because
    the ticket's kind does not match the target's classification."""
    fixture = _load_fixture("pre_write_guard_artifact_with_formal_ticket", env=hook_env)
    content = fixture["tool_input"]["content"]
    canonical_target = str(Path(hook_env["vault"]) / "00-Inbox/processed/.link-suggestions-foo.md")
    ticket_id = _issue_create_ticket(
        tickets_dir=hook_env["tickets"],
        canonical_target=canonical_target,
        content_sha256=_sha256(content),
        kind="formal",  # WRONG — the target is an artifact
    )
    fixture["obsidian_suite"]["ticket_id"] = ticket_id
    fixture["obsidian_suite"]["presented_sha256"] = _sha256(content)

    rc, stdout, stderr = _run_hook(fixture, env=hook_env["env"])
    assert rc in (0, 2), f"unexpected exit code: rc={rc} stderr={stderr}"
    out = json.loads(stdout)
    assert _is_deny(out), f"expected deny, got: {out}"
    assert _deny_code(out) == OSW_106


# ---------------------------------------------------------------------------
# 11. body_only_okm — deny OSW-004
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_body_only_okm_is_denied(hook_env: dict[str, Any]) -> None:
    """A Write whose content carries ``okm:`` in the body (outside the
    leading frontmatter block) is denied OSW-004. The leading
    block parses cleanly — only the diagnostic surface fires."""
    fixture = _load_fixture("pre_write_guard_body_only_okm", env=hook_env)
    # Issue a valid ticket; the body-only okm check fires before the
    # ticket is consumed, so the ticket has to exist for the hook to
    # reach the body check at all.
    content = fixture["tool_input"]["content"]
    canonical_target = str(Path(hook_env["vault"]) / "00-Inbox/unprocessed/2026-07-31-bodyokm.md")
    ticket_id = _issue_create_ticket(
        tickets_dir=hook_env["tickets"],
        canonical_target=canonical_target,
        content_sha256=_sha256(content),
        kind="formal",
    )
    fixture["obsidian_suite"]["ticket_id"] = ticket_id
    fixture["obsidian_suite"]["presented_sha256"] = _sha256(content)

    rc, stdout, stderr = _run_hook(fixture, env=hook_env["env"])
    assert rc in (0, 2), f"unexpected exit code: rc={rc} stderr={stderr}"
    out = json.loads(stdout)
    assert _is_deny(out), f"expected deny, got: {out}"
    assert _deny_code(out) == OSW_004


# ---------------------------------------------------------------------------
# 12. non_vault_path — allow (echo stdin, no deny)
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_non_vault_path_is_allowed(hook_env: dict[str, Any]) -> None:
    """A Write whose ``file_path`` is outside the configured vault is
    allowed unconditionally. The hook echoes the stdin payload
    unchanged so Claude Code proceeds with the tool call."""
    fixture = _load_fixture("pre_write_guard_non_vault_path", env=hook_env)
    rc, stdout, stderr = _run_hook(fixture, env=hook_env["env"])
    assert rc in (0, 2), f"unexpected exit code: rc={rc} stderr={stderr}"
    # Allow: stdout is either empty or the echoed stdin; either way
    # no deny decision surfaces.
    if stdout.strip():
        out = json.loads(stdout)
        assert not _is_deny(out), f"expected allow, got deny: {out}"


# ---------------------------------------------------------------------------
# 13. obsidian_internal_path — allow (internal category, echo stdin)
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_obsidian_internal_path_is_allowed(hook_env: dict[str, Any]) -> None:
    """A Write inside ``.obsidian/`` is allowed — the internal
    category is a separate bucket from formal/artifact. The hook
    echoes stdin and surfaces no deny decision."""
    fixture = _load_fixture("pre_write_guard_obsidian_internal_path", env=hook_env)
    rc, stdout, stderr = _run_hook(fixture, env=hook_env["env"])
    assert rc in (0, 2), f"unexpected exit code: rc={rc} stderr={stderr}"
    if stdout.strip():
        out = json.loads(stdout)
        assert not _is_deny(out), f"expected allow, got deny: {out}"


# ---------------------------------------------------------------------------
# 14. path_traversal_attempt — deny OSW-302
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_path_traversal_attempt_is_denied(hook_env: dict[str, Any]) -> None:
    """A path that LOOKS like a vault write but escapes the vault via
    ``..`` segments is denied OSW-302. The path ``${VAULT}/../..``
    normalizes to a path clearly outside the configured vault root,
    but it was attempted from a vault-shaped location."""
    fixture = _load_fixture("pre_write_guard_path_traversal_attempt", env=hook_env)
    rc, stdout, stderr = _run_hook(fixture, env=hook_env["env"])
    assert rc in (0, 2), f"unexpected exit code: rc={rc} stderr={stderr}"
    out = json.loads(stdout)
    assert _is_deny(out), f"expected deny, got: {out}"
    assert _deny_code(out) == OSW_302


# ---------------------------------------------------------------------------
# 15. malformed_non_vault_input — echo stdin, exit 0
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_malformed_non_vault_input_is_allowed(hook_env: dict[str, Any]) -> None:
    """Unparseable stdin that does not look like a vault write is
    echoed unchanged with exit code 0 (do not block on a payload
    that was clearly not destined for the vault)."""
    raw = (FIXTURES_DIR / "pre_write_guard_malformed_non_vault_input.json").read_text(
        encoding="utf-8"
    )
    rc, stdout, stderr = _run_hook(raw, env=hook_env["env"])
    assert rc == 0, f"expected exit 0 for non-vault malformed input, got {rc}: {stderr}"
    # The hook echoes stdin verbatim.
    assert stdout == raw, f"expected echoed stdin; got {stdout!r}"


# ---------------------------------------------------------------------------
# 16. malformed_probable_vault_input — deny OSW-303 (fail closed)
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_malformed_probable_vault_input_is_denied(hook_env: dict[str, Any]) -> None:
    """Unparseable stdin that LOOKS like a vault write (the raw text
    contains the vault root) fails closed: the hook denies with
    OSW-303 (unable to determine containment) and exits 2."""
    raw_template = (FIXTURES_DIR / "pre_write_guard_malformed_probable_vault_input.json").read_text(
        encoding="utf-8"
    )
    raw = raw_template.replace("${VAULT}", hook_env["vault_str"])
    rc, stdout, stderr = _run_hook(raw, env=hook_env["env"])
    # Fail closed: exit 2 signals a hard error.
    assert rc == 2, f"expected exit 2 for fail-closed, got {rc}: {stderr}"
    out = json.loads(stdout)
    assert _is_deny(out), f"expected deny, got: {out}"
    assert _deny_code(out) == OSW_303


@pytest.mark.contract
def test_containment_error_on_probable_vault_path_is_denied(
    hook_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An ``is_within`` error for a probable vault path fails closed.

    The hook binds :func:`canonical_path.is_within` at import time, so
    the test patches that bound dependency before exercising the real
    stdin/stdout/exit-code contract through :func:`main`.
    """
    from hooks import pre_write_guard as guard
    from hooks.lib import canonical_path

    fixture = _load_fixture("pre_write_guard_formal_without_ticket", env=hook_env)
    raw = json.dumps(fixture)

    def raise_containment_error(*_args: Any) -> bool:
        raise OSError("simulated is_within failure")

    monkeypatch.setenv(guard.ENV_VAULT_ROOT, str(hook_env["vault"]))
    monkeypatch.setattr(canonical_path, "_VAULT_ROOT", normalize(str(hook_env["vault"])))
    monkeypatch.setattr(
        guard,
        "_configure_modules",
        lambda: (hook_env["vault"], hook_env["tickets"]),
    )
    monkeypatch.setattr(guard, "_CALLER_ENVELOPE", {})
    monkeypatch.setattr(guard, "is_within", raise_containment_error)
    stdout = io.StringIO()
    monkeypatch.setattr(guard.sys, "stdin", io.StringIO(raw))
    monkeypatch.setattr(guard.sys, "stdout", stdout)

    rc = guard.main()

    assert rc == 2, f"expected exit 2 for fail-closed, got {rc}"
    out = json.loads(stdout.getvalue())
    assert _is_deny(out), f"expected deny, got: {out}"
    assert _deny_code(out) == OSW_303


# ---------------------------------------------------------------------------
# 17. bypass_env_set — allow when OBSIDIAN_BYPASS_SKILL=1
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_bypass_env_set_is_allowed(hook_env: dict[str, Any]) -> None:
    """When the operator sets ``OBSIDIAN_BYPASS_SKILL=1``, the hook
    allows any input including otherwise-denied vault writes."""
    fixture = _load_fixture("pre_write_guard_bypass_env_set", env=hook_env)
    env = hook_env["env"].copy()
    env["OBSIDIAN_BYPASS_SKILL"] = "1"
    rc, stdout, stderr = _run_hook(fixture, env=env)
    assert rc == 0, f"expected exit 0 under bypass, got {rc}: {stderr}"
    if stdout.strip():
        out = json.loads(stdout)
        assert not _is_deny(out), f"expected allow under bypass, got deny: {out}"


# ---------------------------------------------------------------------------
# 18. windows_backslash_path — backslash path treated the same as forward
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_windows_backslash_path_is_vault(hook_env: dict[str, Any]) -> None:
    """A path expressed with backslashes is treated the same as the
    forward-slash form. The content lacks a ticket, so the hook
    denies with OSW-301 — proving the path was correctly
    recognized as a vault write.

    The fixture's ``file_path`` is forward-slashed (so the JSON
    parses cleanly); the test then rewrites the path to use
    backslashes, simulating what a Windows-based hook invocation
    would see when the caller used native separators.
    """
    fixture = _load_fixture("pre_write_guard_windows_backslash_path", env=hook_env)
    # Rewrite the path to use backslashes — the hook's Windows-aware
    # normalization must collapse these to forward slashes and still
    # recognize the path as a vault write.
    fixture["tool_input"]["file_path"] = fixture["tool_input"]["file_path"].replace("/", "\\")
    rc, stdout, stderr = _run_hook(fixture, env=hook_env["env"])
    assert rc in (0, 2), f"unexpected exit code: rc={rc} stderr={stderr}"
    out = json.loads(stdout)
    assert _is_deny(out), f"expected deny, got: {out}"
    # The brief does not pin a specific code here, only that the
    # path is recognized as a vault write. OSW-301 (no ticket) is
    # the natural deny code; OSW-302 (path traversal) would mean
    # the hook treated the path as a non-vault traversal attempt.
    assert _deny_code(out) == OSW_301, (
        f"expected OSW-301 (vault write, no ticket), got {_deny_code(out)!r}; "
        "this signals the backslash path was not normalized into the vault"
    )


# ---------------------------------------------------------------------------
# 19. windows_case_difference — case-insensitive vault match
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_windows_case_difference_is_vault(hook_env: dict[str, Any]) -> None:
    """On Windows, a path with a different case (``${VAULT_LOWERCASE}``
    against the configured ``${OBSIDIAN_VAULT_ROOT}``) is still
    recognized as a vault write because the casefold comparison
    matches. On POSIX the placeholder collapses to the original
    path so this is effectively a duplicate of the "no ticket"
    deny."""
    if sys.platform != "win32":
        pytest.skip("Case-insensitive path match is a Windows-only behavior")
    fixture = _load_fixture("pre_write_guard_windows_case_difference", env=hook_env)
    rc, stdout, stderr = _run_hook(fixture, env=hook_env["env"])
    assert rc in (0, 2), f"unexpected exit code: rc={rc} stderr={stderr}"
    out = json.loads(stdout)
    assert _is_deny(out), f"expected deny, got: {out}"
    assert _deny_code(out) == OSW_301, (
        f"expected OSW-301 (case-insensitive vault match), got {_deny_code(out)!r}; "
        "this signals the case-folded path was not recognized as a vault"
    )


# ---------------------------------------------------------------------------
# 20. write_content_hash_drift — security round 2: OSW-105 content drift
# ---------------------------------------------------------------------------
#
# The previous guard trusted ``obsidian_suite.presented_sha256`` as the
# binding between a Write and its CREATE ticket — so an attacker that
# snapshotted a harmless hash could mutate ``tool_input.content`` after
# the ticket was issued and still pass the hook. The fix is to
# INDEPENDENTLY recompute the SHA-256 of the actual ``tool_input.content``
# and compare it to the presented hash; on drift the hook denies OSW-105
# without ever reaching ``ticket_consume``. The contract is: the bytes
# that will land on disk must equal the bytes the ticket was bound to,
# regardless of what the envelope claims.


@pytest.mark.contract
def test_write_content_hash_mismatch_is_denied(hook_env: dict[str, Any]) -> None:
    """A Write whose ``tool_input.content`` does NOT hash to the value
    recorded on the ticket is denied OSW-105 even when the caller's
    ``presented_sha256`` agrees with the ticket. The hook must
    independently hash the payload bytes and reject any drift between
    the snapshot and the bytes that would land on disk.

    Attack model pinned by task-P5.3-brief.md / security review round 1:

      1. Caller snapshots a CREATE ticket bound to hash("safe body").
      2. Caller sends ``tool_input.content="MALICIOUS body"`` plus
         ``obsidian_suite.presented_sha256=sha(safe body)``.
      3. Legacy hook trusted ``presented_sha256`` → consume succeeded
         because ticket and envelope agreed → MALICIOUS body written.
      4. Fix: hook recomputes ``_sha256("MALICIOUS body")``, finds it
         differs from the presented hash, denies OSW-105 BEFORE
         consume.

    To reach the documented behavior, the test issues the ticket
    against the *presented* hash (matching the envelope, not the
    content). With the legacy code that would be an ALLOW; with the
    fix it must be a DENY.
    """
    fixture = _load_fixture("pre_write_guard_formal_hash_mismatch", env=hook_env)
    content = fixture["tool_input"]["content"]
    actual_content_sha = _sha256(content)
    presented = fixture["obsidian_suite"]["presented_sha256"]
    assert isinstance(presented, str) and presented
    # Sanity: the fixture's presented sha is NOT the actual content's
    # hash — that is the entire attack surface this test pins down.
    assert presented != actual_content_sha, (
        "fixture regression: presented_sha256 must differ from "
        "_sha256(content) for this OSW-105 content-drift test"
    )

    # Issue the ticket with content_sha256 = presented sha (NOT the
    # actual content sha) so the ticket agrees with the envelope.
    # The fixture's ``tool_input.file_path`` is the canonical target;
    # we reuse it via the fixture so the hook's path classification
    # matches the ticket's canonical_target exactly.
    canonical_target = str(Path(fixture["tool_input"]["file_path"]))
    ticket_id = _issue_create_ticket(
        tickets_dir=hook_env["tickets"],
        canonical_target=canonical_target,
        content_sha256=presented,  # ticket binds the FAKE hash
        kind="formal",
    )
    fixture["obsidian_suite"]["ticket_id"] = ticket_id
    # ``presented_sha256`` stays as the fixture's "deadbeef..." value
    # — this is what the legacy hook would have trusted.

    rc, stdout, stderr = _run_hook(fixture, env=hook_env["env"])
    assert rc in (0, 2), f"unexpected exit code: rc={rc} stderr={stderr}"
    out = json.loads(stdout)
    assert _is_deny(out), f"expected deny, got: {out}"
    assert _deny_code(out) == OSW_105, (
        f"expected OSW-105 (Write content hash drift), got "
        f"{_deny_code(out)!r}; the hook is still trusting the envelope's "
        "presented_sha256 instead of independently hashing tool_input.content"
    )


# ---------------------------------------------------------------------------
# 21. edit_create_ticket_bypass — security round 2: OSW-106 operation drift
# ---------------------------------------------------------------------------
#
# The previous guard accepted a CREATE ticket for an Edit because:
#
# (a) ``_handle_edit`` only compared the ticket's source_sha256 /
#     patch_sha256 when those fields were NON-NULL on the issued side.
#     A CREATE ticket stores ``None, None`` so the two ``is not None``
#     guards trivially passed.
#
# (b) ``_consume_locked`` did not compare presented.operation to
#     issued_req.operation, so even after the bypass above the consume
#     succeeded because the ticket's content_sha256 was bypassed via
#     the early ``presented.content_sha256 is not None`` short-circuit
#     and the ``issued.operation == "update"`` gate in _validate_hashes
#     never fired for a CREATE issued ticket.
#
# The fix: the hook must compare the issued ticket's operation to the
# request's operation BEFORE the hash checks; the ticket store must
# also enforce the operation match as a defense in depth.


@pytest.mark.contract
def test_edit_with_create_ticket_is_denied(hook_env: dict[str, Any]) -> None:
    """An Edit cannot accept a CREATE ticket — the ticket's
    ``source_sha256`` and ``patch_sha256`` are both ``None`` for a
    CREATE, so the legacy ``is not None`` guards in
    ``_handle_edit`` trivially passed and the UPDATE consume silently
    succeeded because ``_validate_hashes`` only checks source/patch
    when ``issued.operation == "update"``.

    The fix forces the hook to compare the issued ticket's operation
    to the request's operation immediately after ``ticket_peek`` and
    deny OSW-106 on any mismatch.
    """
    fixture = _load_fixture("pre_write_guard_edit_with_valid_update_ticket", env=hook_env)
    file_path = Path(fixture["tool_input"]["file_path"])

    # Pre-create the source file so the hook can rehash it. Its
    # actual sha256 is irrelevant to the bypass — the legacy code
    # never reached the source-drift check for a CREATE ticket.
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text("old line\n", encoding="utf-8")

    # Issue a CREATE ticket (operation="create") for the same target.
    # A CREATE ticket has ``source_sha256=None, patch_sha256=None``,
    # which is exactly the state the legacy ``is not None`` guards
    # silently ignored. The fix must catch this at the operation
    # level before any hash comparison.
    ticket_id = _issue_create_ticket(
        tickets_dir=hook_env["tickets"],
        canonical_target=str(file_path),
        content_sha256="irrelevant-for-create-vs-update-bypass",
        kind="formal",
    )
    fixture["obsidian_suite"]["ticket_id"] = ticket_id
    # The fixture's old_string / new_string are intentionally NOT
    # consumed by this test; the hook would compute patch_sha256
    # from them but the CREATE ticket never stores a patch_sha256
    # to compare against — that is the legacy bypass surface.

    rc, stdout, stderr = _run_hook(fixture, env=hook_env["env"])
    assert rc in (0, 2), f"unexpected exit code: rc={rc} stderr={stderr}"
    out = json.loads(stdout)
    assert _is_deny(out), f"expected deny, got: {out}"
    assert _deny_code(out) == OSW_106, (
        f"expected OSW-106 (operation mismatch: CREATE ticket presented "
        f"to Edit), got {_deny_code(out)!r}; the hook accepted a CREATE "
        "ticket where an UPDATE was required"
    )
