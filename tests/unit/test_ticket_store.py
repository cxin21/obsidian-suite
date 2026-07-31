"""P3.1 — RED tests for the ticket-store module.

Per ``task-P3.1-brief.md`` and ``task-P3.2-brief.md``, ``hooks.lib.ticket_store``
is the single source of truth for one-time write tickets in obsidian-suite.
The writer (P4) calls ``configure()`` once at startup, then ``issue()`` to
mint a :class:`Ticket` and ``consume()`` to atomically validate and retire
the ticket.

Nine required tests cover the exact contract pinned by the brief:

1. ``test_issue_ticket_returns_id_and_path`` — ``issue()`` returns a Ticket
   with a non-empty ``id`` and a ``state_path`` inside the configured state
   dir.
2. ``test_consume_succeeds_once`` — first ``consume()`` succeeds; ticket
   state moves to ``.consumed`` and is deleted.
3. ``test_consume_twice_raises_consumed`` — second ``consume()`` of the
   same id raises ``OSW-103``.
4. ``test_expired_ticket_raises_expired`` — backdating ``issued_at`` so
   that ``expires_at`` is in the past raises ``OSW-102`` on ``consume``.
5. ``test_path_mismatch_raises_path_mismatch`` — ``consume()`` with a
   different ``canonical_target`` than the issued ticket raises
   ``OSW-104``.
6. ``test_hash_mismatch_raises_hash_mismatch`` — ``consume()`` with a
   different ``content_sha256`` (or ``source_sha256`` / ``patch_sha256``
   for update) than the issued ticket raises ``OSW-105``.
7. ``test_formal_vs_artifact_ticket_not_interchangeable`` — a ticket
   issued for ``kind="formal"`` raises ``OSW-106`` when presented with
   ``kind="artifact"`` (and vice versa).
8. ``test_state_dir_permissions_owner_only`` — on POSIX, the ticket file
   is mode ``0o600`` after ``issue()``. Skipped on Windows because the
   ACL API differs (``@pytest.mark.skip_on_windows_acl``).
9. ``test_atomic_consume_under_concurrent_callers`` — two threads racing
   on the same ticket via a ``threading.Barrier``: one wins, the other
   gets ``OSW-103`` (Consumed).

Hard rules pinned by the brief:

- ``TicketRequest`` carries ``operation`` (``create`` / ``update``),
  ``content_sha256`` (None for update-only patch), ``source_sha256`` /
  ``patch_sha256`` (required for update), ``kind`` (``formal`` /
  ``artifact``), and ``ttl_seconds`` defaulting to 30.
- ``consume()`` validates EVERY field; one mismatch is enough to raise.
- Atomic write: ticket file = ``{id}.json`` after ``{id}.json.lock`` via
  ``os.replace``; consumption renames to ``{id}.consumed`` then deletes.
- Permission tightening: ``os.chmod(state_path, 0o600)`` on POSIX; on
  Windows the chmod call is skipped (ACL API differs).
- The concurrent test uses ``threading.Barrier`` so both threads attempt
  ``consume`` simultaneously; the contract requires exactly one winner.
"""

from __future__ import annotations

import hashlib
import json
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

# Imports will FAIL until P3.2 lands; that is the RED signal.
from hooks.lib.canonical_path import configure_vault_root, normalize
from hooks.lib.ticket_store import (
    Ticket,
    TicketError,
    TicketRequest,
    configure,
    consume,
    issue,
)

IS_WINDOWS: bool = sys.platform == "win32"


# ---------------------------------------------------------------------------
# Marker: skip-on-Windows ACL
# ---------------------------------------------------------------------------

skip_on_windows_acl = pytest.mark.skipif(
    IS_WINDOWS,
    reason=(
        "chmod 0o600 has no effect on Windows ACLs; ACL API differs. "
        "Mark this test as skipped on Windows and verify permission only on POSIX."
    ),
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _sha256(s: str) -> str:
    """Return the SHA-256 hex digest of ``s``."""
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


@pytest.fixture
def state_dir(tmp_path: Path) -> Path:
    """Fresh, isolated ticket-store state directory inside ``tmp_path``.

    The state dir is empty on entry; ``configure()`` is NOT called here so
    each test can choose its own configuration. The fixture returns the
    directory itself so tests can configure and inspect directly.
    """
    d = tmp_path / "tickets"
    d.mkdir()
    return d


@pytest.fixture
def configured_state(state_dir: Path):
    """Configure the ticket store to use ``state_dir``; return a teardown
    hook that callers can use to verify writes.

    Yields the state directory path. ``configure()`` writes a module-level
    singleton; subsequent tests will overwrite it, but we never run in
    parallel so the reset is automatic.
    """
    configure(state_dir)
    return state_dir


def _make_request(
    *,
    path: str = "10-Projects/decision.md",
    operation: str = "create",
    content: str = "hello",
    source: str | None = None,
    patch: str | None = None,
    kind: str = "formal",
    ttl_seconds: int = 30,
    target_vault: Path | None = None,
) -> TicketRequest:
    """Build a valid :class:`TicketRequest` for tests.

    Defaults to a CREATE-formal request for ``"10-Projects/decision.md"``
    with hashed content ``"hello"``. Tests that need different shapes
    override the relevant kwargs.
    """
    if target_vault is None:
        # Bare-bones CanonicalPath with no vault context. We never call
        # ``classify`` in the ticket store, so a vault-relative string is
        # all we need.
        canonical_target = normalize(path)
    else:
        configure_vault_root(target_vault)
        canonical_target = normalize(path)

    return TicketRequest(
        canonical_target=canonical_target,
        operation=operation,  # type: ignore[arg-type]
        content_sha256=_sha256(content),
        source_sha256=_sha256(source) if source is not None else None,
        patch_sha256=_sha256(patch) if patch is not None else None,
        kind=kind,  # type: ignore[arg-type]
        ttl_seconds=ttl_seconds,
    )


# ---------------------------------------------------------------------------
# 1. issue() returns a Ticket with id and state_path
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_issue_ticket_returns_id_and_path(configured_state: Path) -> None:
    """``issue()`` returns a :class:`Ticket` whose ``id`` is a non-empty
    string and whose ``state_path`` is inside the configured state dir.

    The on-disk artifact is a file named ``{id}.json`` containing valid
    JSON with the ticket metadata, exactly per the P3.2 brief.
    """
    req = _make_request()
    ticket = issue(req)

    assert isinstance(ticket, Ticket)
    assert isinstance(ticket.id, str)
    assert len(ticket.id) > 0
    # state_path is built from the configured state dir.
    assert ticket.state_path.parent == configured_state
    assert ticket.state_path.name == f"{ticket.id}.json"
    # state_path matches the parent dir.
    state_path = ticket.state_path
    assert state_path.exists()
    # The on-disk file is valid JSON.
    data = json.loads(state_path.read_text(encoding="utf-8"))
    assert data["id"] == ticket.id
    assert data["canonical_target"] == req.canonical_target.canonical
    assert data["content_sha256"] == req.content_sha256
    assert data["kind"] == req.kind
    # times are ISO 8601 strings.
    assert "issued_at" in data and "expires_at" in data


# ---------------------------------------------------------------------------
# 2. consume() succeeds exactly once
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_consume_succeeds_once(configured_state: Path) -> None:
    """First ``consume()`` of a valid ticket succeeds; subsequent calls
    raise ``OSW-103``.

    The atomic write contract:

    * The ticket file is renamed to ``{id}.consumed`` briefly, then
      deleted.
    * No ``{id}.json`` or ``{id}.consumed`` remains on disk after a
      successful consume.
    """
    req = _make_request()
    ticket = issue(req)
    consume(ticket.id, req)
    # After a successful consume, the ticket file is gone.
    assert not (configured_state / f"{ticket.id}.json").exists()
    assert not (configured_state / f"{ticket.id}.consumed").exists()

    # Second consume raises OSW-103 (consumed).
    with pytest.raises(TicketError) as exc_info:
        consume(ticket.id, req)
    assert exc_info.value.code == "OSW-103"


# ---------------------------------------------------------------------------
# 3. consume() twice -> Consumed
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_consume_twice_raises_consumed(configured_state: Path) -> None:
    """A second ``consume()`` on the same ticket raises
    :class:`TicketError` with ``code == "OSW-103"``.

    This is the explicit double-consume path that distinguishes
    consumed from missing/expired/malformed.
    """
    req = _make_request()
    ticket = issue(req)
    consume(ticket.id, req)
    with pytest.raises(TicketError) as exc_info:
        consume(ticket.id, req)
    assert (
        getattr(exc_info.value, "code", None) == "OSW-103"
    ), f"double-consume must surface as OSW-103, got {exc_info.value!r}"


# ---------------------------------------------------------------------------
# 4. Expired ticket
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_expired_ticket_raises_expired(
    configured_state: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ticket whose ``expires_at`` has elapsed raises
    :class:`TicketError` with ``code == "OSW-102"`` on ``consume``.

    We patch the module's internal ``_now()`` to make the test
    deterministic: issue, then advance fake time past ``expires_at``,
    then consume.
    """
    from hooks.lib import ticket_store

    # Issue at t0 with ttl=10 (so expires at t0+10).
    req = _make_request(ttl_seconds=10)
    # Pin "now" while issuing so we can compute the exact issued_at.
    fake_now = datetime(2026, 8, 1, 12, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(ticket_store, "_now", lambda: fake_now)
    ticket = issue(req)
    # Now advance fake time past expires_at.
    monkeypatch.setattr(ticket_store, "_now", lambda: fake_now + timedelta(seconds=11))
    with pytest.raises(TicketError) as exc_info:
        consume(ticket.id, req)
    assert (
        getattr(exc_info.value, "code", None) == "OSW-102"
    ), f"expired ticket must surface as OSW-102, got {exc_info.value!r}"


# ---------------------------------------------------------------------------
# 5. Path mismatch
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_path_mismatch_raises_path_mismatch(configured_state: Path) -> None:
    """``consume()`` with a different ``canonical_target`` than the
    issued ticket raises :class:`TicketError` with ``code == "OSW-104"``.
    """
    req_issued = _make_request(path="10-Projects/decision.md")
    ticket = issue(req_issued)
    # Present a different canonical_target.
    req_presented = _make_request(path="10-Projects/other-note.md")
    with pytest.raises(TicketError) as exc_info:
        consume(ticket.id, req_presented)
    assert (
        getattr(exc_info.value, "code", None) == "OSW-104"
    ), f"path mismatch must surface as OSW-104, got {exc_info.value!r}"


# ---------------------------------------------------------------------------
# 6. Hash mismatch
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_hash_mismatch_raises_hash_mismatch(configured_state: Path) -> None:
    """``consume()`` with a different ``content_sha256`` than the issued
    ticket raises :class:`TicketError` with ``code == "OSW-105"``.

    Also exercises the update path: a ticket issued for update with
    ``source_sha256=A`` raises ``OSW-105`` when presented with
    ``source_sha256=B``.
    """
    # --- create-path: content_sha256 mismatch ---
    req_issued = _make_request(content="hello")
    ticket = issue(req_issued)
    req_presented = _make_request(content="goodbye")
    with pytest.raises(TicketError) as exc_info:
        consume(ticket.id, req_presented)
    assert (
        getattr(exc_info.value, "code", None) == "OSW-105"
    ), f"content-hash mismatch must surface as OSW-105, got {exc_info.value!r}"

    # --- update-path: source_sha256 mismatch ---
    req_issued2 = _make_request(
        operation="update",
        content="newbody",
        source="oldbody-v1",
        patch="--- old ---\n+++ new +++\n-oldbody\n+newbody",
    )
    ticket2 = issue(req_issued2)
    # Present with a different source_sha256.
    req_presented2 = _make_request(
        operation="update",
        content="newbody",
        source="oldbody-v2-DIFFERENT",
        patch="--- old ---\n+++ new +++\n-oldbody\n+newbody",
    )
    with pytest.raises(TicketError) as exc_info2:
        consume(ticket2.id, req_presented2)
    assert (
        getattr(exc_info2.value, "code", None) == "OSW-105"
    ), f"source-hash mismatch must surface as OSW-105, got {exc_info2.value!r}"


# ---------------------------------------------------------------------------
# 7. Formal vs artifact non-interchangeability
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_formal_vs_artifact_ticket_not_interchangeable(
    configured_state: Path,
) -> None:
    """A ticket issued for ``kind="formal"`` raises :class:`TicketError`
    with ``code == "OSW-106"`` when presented with ``kind="artifact"``,
    and vice versa.
    """
    req_formal = _make_request(kind="formal")
    ticket = issue(req_formal)

    # Present an artifact request with matching path/hashes (only kind differs).
    req_artifact = _make_request(
        kind="artifact",
        content="hello",  # same content so only kind is the diff
    )
    with pytest.raises(TicketError) as exc_info:
        consume(ticket.id, req_artifact)
    assert (
        getattr(exc_info.value, "code", None) == "OSW-106"
    ), f"kind mismatch must surface as OSW-106, got {exc_info.value!r}"

    # Reverse direction: artifact issued, formal presented.
    req_artifact2 = _make_request(path="00-Inbox/x.md", kind="artifact")
    ticket2 = issue(req_artifact2)
    req_formal2 = _make_request(path="00-Inbox/x.md", kind="formal", content="hello")
    with pytest.raises(TicketError) as exc_info2:
        consume(ticket2.id, req_formal2)
    assert getattr(exc_info2.value, "code", None) == "OSW-106"


# ---------------------------------------------------------------------------
# 8. State dir permissions (POSIX only)
# ---------------------------------------------------------------------------


@skip_on_windows_acl
@pytest.mark.unit
def test_state_dir_permissions_owner_only(configured_state: Path) -> None:
    """After ``issue()``, the ticket file is mode ``0o600`` on POSIX.

    Windows ACLs differ from POSIX mode bits and are out of scope for
    this contract (the brief explicitly says: skip on Windows, do not
    call ``icacls``). The marker ensures this test is skipped — not
    silently passing — on Windows.
    """
    req = _make_request()
    ticket = issue(req)
    stat_result = ticket.state_path.stat()
    mode = stat_result.st_mode & 0o777
    assert mode == 0o600, f"ticket file mode must be 0o600 on POSIX, got {oct(mode)}"


# ---------------------------------------------------------------------------
# 9. Atomic consume under concurrent callers
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_atomic_consume_under_concurrent_callers(configured_state: Path) -> None:
    """Two threads racing on ``consume()`` of the same ticket via a
    ``threading.Barrier``: exactly one wins, the other raises
    :class:`TicketError` with ``code == "OSW-103"`` (Consumed).

    This must be deterministic on Windows AND POSIX. The barrier releases
    both threads simultaneously so any race condition (lost-update,
    double-consume) is caught here rather than in production. The
    contract is: ticket is consumed at most once, even with arbitrary
    thread scheduling.
    """
    req = _make_request()
    ticket = issue(req)

    results: list[Exception | str] = []
    barrier = threading.Barrier(2)

    def worker() -> None:
        barrier.wait()
        try:
            consume(ticket.id, req)
            results.append("ok")
        except TicketError as exc:
            results.append(exc)

    t1 = threading.Thread(target=worker)
    t2 = threading.Thread(target=worker)
    t1.start()
    t2.start()
    t1.join(timeout=5.0)
    t2.join(timeout=5.0)

    # Both threads must have completed (no hangs).
    assert len(results) == 2, f"both threads must complete, got {results!r}"

    ok_count = sum(1 for r in results if r == "ok")
    error_count = sum(1 for r in results if isinstance(r, Exception))
    assert ok_count == 1, f"exactly one thread must win, got {ok_count} winners"
    assert error_count == 1, f"exactly one thread must lose, got {error_count} losers"

    # The losing thread must raise OSW-103 (Consumed), NOT OSW-101 (missing)
    # or any other code. After one successful consume, the file is gone
    # for the second arrival, but the contract demands this be reported
    # as Consumed, not Missing — otherwise a fast-loser can be confused
    # with a crash.
    losing = next(r for r in results if isinstance(r, Exception))
    assert (
        getattr(losing, "code", None) == "OSW-103"
    ), f"losing thread must report OSW-103 (Consumed), got {losing!r}"
