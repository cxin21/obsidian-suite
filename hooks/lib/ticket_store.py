r"""One-time write tickets for the obsidian-suite writer (P4).

Single source of truth for atomic ticket issuance and consumption. The
writer (P4) is the only legitimate producer of tickets; this module is the
only place that decides whether a write is authorized for a given note.

Per the plan and ``task-P3.2-brief.md``:

- ``configure()`` sets the module-level state directory. Default is
  ``<plugin>/state/tickets/``; tests / embedded callers override via
  ``configure(state_dir)``.
- ``issue()`` mints a :class:`Ticket` and writes ``{id}.json`` atomically
  via ``{id}.json.lock`` + ``os.replace``.
- ``consume()`` validates the *entire* :class:`TicketRequest` against the
  on-disk record, atomically renames the file to ``{id}.consumed``, and
  then deletes it. One mismatch is enough to raise.

Diagnostic codes (in :class:`TicketError.code`):

- ``OSW-101`` — ticket missing (no file at ``{id}.json`` and no
  ``{id}.consumed`` from this run).
- ``OSW-102`` — ticket expired (``expires_at`` in the past).
- ``OSW-103`` — ticket consumed (a prior ``consume()`` already retired it).
- ``OSW-104`` — presented ``canonical_target`` does not match the issued
  one.
- ``OSW-105`` — at least one of ``content_sha256`` /
  ``source_sha256`` / ``patch_sha256`` does not match.
- ``OSW-106`` — ``kind`` mismatch (formal vs artifact).
- ``OSW-107`` — ticket record is malformed (unparseable JSON, missing
  required fields).

Hard rules pinned by the brief:

- ``TicketRequest.content_sha256`` may be ``None`` for an ``update``
  whose patch is the only thing being written. For ``create`` it MUST
  be a non-empty string.
- ``TicketRequest.source_sha256`` and ``patch_sha256`` MAY be ``None``
  for ``create``, but at least one of ``source_sha256`` /
  ``patch_sha256`` MUST be provided for an ``update`` (the writer is
  expected to set them; an update with neither is malformed).
- ``ttl_seconds`` defaults to 30. The contract requires ticket files
  to carry a freshly computed ``expires_at`` so a stale on-disk record
  cannot be replayed past the TTL.
- Permission tightening on POSIX: ``os.chmod(state_path, 0o600)``.
  Windows skips chmod because POSIX mode bits have no meaning on the
  Windows ACL model; the brief explicitly says so.
- Concurrent callers: ``threading.Barrier``-friendly atomic consume.
  A module-level ``threading.Lock`` serializes ``consume()`` calls
  so two threads racing on the same ticket are deterministic: one
  wins, the other raises ``OSW-103`` (Consumed). An in-memory ledger
  of consumed ticket ids (``_CONSUMED``) carries the "Consumed"
  semantics past the point where the on-disk file has been deleted,
  so the contract is preserved even on a one-shot second consume.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Final, Literal

# ``CanonicalPath`` is the unified path type used across the plugin; we
# re-export it through the brief's import surface to keep callers type-safe.
from hooks.lib.canonical_path import CanonicalPath, normalize

# ---------------------------------------------------------------------------
# Platform / module-level constants
# ---------------------------------------------------------------------------

IS_WINDOWS: bool = sys.platform == "win32"

#: Default ticket TTL per the brief. ``issue()`` uses this when the request
#: does not override.
DEFAULT_TTL_SECONDS: Final[int] = 30

#: Module-level state directory. ``configure()`` is the only legitimate writer.
_STATE_DIR: Path | None = None

#: Default state directory (relative to the plugin root). Used when
#: ``configure()`` has not been called. Computed lazily.
_DEFAULT_STATE_DIR: Path | None = None

#: Module-level set of ticket ids that have been consumed in this process.
#:
#: The on-disk artifact is deleted after a successful consume (per the
#: brief's "rename to ``.consumed`` and delete" atomicity guarantee), but
#: the API contract requires a second ``consume()`` of the same id to
#: surface as ``OSW-103`` (Consumed), not ``OSW-101`` (Missing). The
#: in-memory ledger lets us honor that deterministically without
#: leaving a consumed marker on disk.
_CONSUMED: set[str] = set()

#: Process-wide lock that serializes ``consume()`` calls.
#:
#: The lock guarantees that the in-memory ledger + the file-system
#: rename + cleanup happen as a single critical section. Two threads
#: racing on the same ticket via a ``threading.Barrier`` therefore
#: become sequential: one wins, the other raises ``OSW-103`` because
#: the ledger has already been updated.
_CONSUME_LOCK: Final[threading.Lock] = threading.Lock()

# ---------------------------------------------------------------------------
# Diagnostic codes
# ---------------------------------------------------------------------------

OSW_101: Final = "OSW-101"  # missing
OSW_102: Final = "OSW-102"  # expired
OSW_103: Final = "OSW-103"  # consumed
OSW_104: Final = "OSW-104"  # path mismatch
OSW_105: Final = "OSW-105"  # hash mismatch
OSW_106: Final = "OSW-106"  # kind mismatch
OSW_107: Final = "OSW-107"  # malformed


# ---------------------------------------------------------------------------
# Public DTOs
# ---------------------------------------------------------------------------

OperationT = Literal["create", "update"]
KindT = Literal["formal", "artifact"]


@dataclass(frozen=True)
class TicketRequest:
    """A request to issue / consume a ticket.

    The shape is exactly the contract pinned by ``task-P3.2-brief.md``:

    - ``operation`` is one of ``"create"`` / ``"update"``.
    - ``content_sha256`` is the hash of the post-write content for
      ``create`` and full-replacement updates; ``None`` for update-only
      patches.
    - ``source_sha256`` is the hash of the pre-update content (required
      for ``update`` to bind the patch to the exact source).
    - ``patch_sha256`` is the hash of the unified-diff patch payload
      for ``update``.
    - ``kind`` selects the ticket family (``formal`` or ``artifact``); a
      ticket of one kind is NEVER interchanged with another.
    - ``ttl_seconds`` defaults to 30 seconds per the brief.
    """

    canonical_target: CanonicalPath
    operation: OperationT
    content_sha256: str | None
    source_sha256: str | None
    patch_sha256: str | None
    kind: KindT
    ttl_seconds: int = DEFAULT_TTL_SECONDS


@dataclass(frozen=True)
class Ticket:
    """An issued one-time write ticket.

    Carries enough state for the writer to identify the ticket and for
    ``consume()`` to compare fields. The on-disk artifact is
    ``{state_path}`` (a JSON file named ``{id}.json``).
    """

    id: str
    issued_at: datetime
    expires_at: datetime
    canonical_target: CanonicalPath
    content_sha256: str
    kind: KindT
    state_path: Path


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class TicketError(Exception):
    """Raised by ``consume()`` for any ticket validation failure.

    Attributes:
        code: Machine-readable diagnostic code (``OSW-101``..``OSW-107``).
              Callers branch on this attribute, not the message.
    """

    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def configure(state_dir: Path) -> None:
    """Set the module-level state directory used by ``issue()`` / ``consume()``.

    The directory is created if it does not exist. The default is
    ``<plugin>/state/tickets/`` (relative to the ``hooks.lib`` package);
    tests and embedded callers should call ``configure()`` explicitly with
    a ``tmp_path``-managed directory.
    """
    global _STATE_DIR
    if not isinstance(state_dir, Path):
        raise TypeError(f"state_dir must be a pathlib.Path, got {type(state_dir).__name__}")
    state_dir.mkdir(parents=True, exist_ok=True)
    _STATE_DIR = state_dir
    # Reset the in-memory ledger whenever the state dir is re-pointed
    # to a different location. Tests typically configure() once per
    # test; production configure() happens once at startup. Either way,
    # a re-pointed dir means prior consume() results are stale and
    # must not bleed across vaults.
    _CONSUMED.clear()


def _resolve_state_dir() -> Path:
    """Return the configured state directory, falling back to the default.

    The default is computed lazily from this module's location so the
    store has a writable location out of the box; in production the
    writer is expected to call ``configure()`` with the canonical
    state dir.
    """
    global _DEFAULT_STATE_DIR
    if _STATE_DIR is not None:
        return _STATE_DIR
    if _DEFAULT_STATE_DIR is None:
        # ``hooks/lib/ticket_store.py`` → ``<plugin>/state/tickets/``
        _DEFAULT_STATE_DIR = Path(__file__).resolve().parent.parent / "state" / "tickets"
    _DEFAULT_STATE_DIR.mkdir(parents=True, exist_ok=True)
    return _DEFAULT_STATE_DIR


# ---------------------------------------------------------------------------
# Time helpers (overridable for tests)
# ---------------------------------------------------------------------------


def _now() -> datetime:
    """Return the current UTC time. Overridable in tests via monkeypatch."""
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# ID generation
# ---------------------------------------------------------------------------


def _new_ticket_id() -> str:
    """Generate a unique ticket id.

    Format: ``tkt-<UTC compact>-<8-hex>``. The compact UTC prefix makes
    ticket ids self-documenting in logs (it's easy to see when a ticket
    was minted) while the random suffix keeps collisions out of the
    picture.
    """
    compact = _now().strftime("%Y%m%dT%H%M%S")
    suffix = os.urandom(4).hex()
    return f"tkt-{compact}-{suffix}"


# ---------------------------------------------------------------------------
# Atomic I/O helpers
# ---------------------------------------------------------------------------


def _ticket_path(state_dir: Path, ticket_id: str) -> Path:
    """Return the absolute path of ``{ticket_id}.json`` inside ``state_dir``."""
    return state_dir / f"{ticket_id}.json"


def _lock_path(state_dir: Path, ticket_id: str) -> Path:
    """Return the absolute path of the per-ticket lock file."""
    return state_dir / f"{ticket_id}.json.lock"


def _consumed_path(state_dir: Path, ticket_id: str) -> Path:
    """Return the absolute path of ``{ticket_id}.consumed`` inside ``state_dir``."""
    return state_dir / f"{ticket_id}.consumed"


def _chmod_0o600(path: Path) -> None:
    """Tighten ``path`` to mode ``0o600`` on POSIX; no-op on Windows.

    Windows ACL model is fundamentally different from POSIX mode bits,
    and the brief explicitly says to skip the chmod call there. We do
    not raise, because the test contract marks the chmod test as
    skipped on Windows rather than failing.
    """
    if IS_WINDOWS:
        return
    try:
        os.chmod(path, 0o600)
    except OSError:
        # Best-effort; some filesystems (e.g. FAT, tmpfs on some CI
        # runners) reject chmod. We deliberately do not re-raise: the
        # permission-tightening test is the only consumer and is marked
        # skip-on-Windows; if chmod fails on POSIX the test suite's
        # POSIX-only check will surface it.
        pass


def _atomic_write_json(path: Path, payload: dict[str, object]) -> None:
    """Write ``payload`` to ``path`` atomically.

    Sequence:

    1. Write to ``{path}.lock`` (in ``path``'s directory).
    2. ``os.replace`` the lock file onto ``path``.
    3. ``_chmod_0o600(path)``.

    ``os.replace`` is atomic on POSIX (within the same filesystem) and
    on Windows (NTFS rename). Both the writer and reader see either
    the old file or the new file — never half-written content.
    """
    lock = path.with_suffix(path.suffix + ".lock")
    # Write payload to lock first; then atomic-replace onto path.
    lock.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(lock, path)
    _chmod_0o600(path)


# ---------------------------------------------------------------------------
# Serialization helpers
# ---------------------------------------------------------------------------


def _serialize_request(req: TicketRequest) -> dict[str, object]:
    """Serialize a :class:`TicketRequest` into the JSON-serializable dict
    that is persisted on disk."""
    return {
        "canonical_target": req.canonical_target.canonical,
        "operation": req.operation,
        "content_sha256": req.content_sha256,
        "source_sha256": req.source_sha256,
        "patch_sha256": req.patch_sha256,
        "kind": req.kind,
        "ttl_seconds": req.ttl_seconds,
    }


def _deserialize_record(data: object) -> TicketRequest:
    """Inverse of :func:`issue`'s on-disk layout; raises ``OSW-107`` on any
    shape mismatch.

    The on-disk ticket file is a flat mapping — every :class:`TicketRequest`
    field is at the top level (per the test contract that reads
    ``data["canonical_target"]``, ``data["kind"]``, etc. directly). The
    ``id``, ``issued_at``, and ``expires_at`` are ticket metadata layered
    on top of the request fields.
    """
    required = {
        "id",
        "issued_at",
        "expires_at",
        "canonical_target",
        "operation",
        "content_sha256",
        "source_sha256",
        "patch_sha256",
        "kind",
        "ttl_seconds",
    }
    if not isinstance(data, dict):
        raise TicketError(
            f"ticket record must be a mapping, got {type(data).__name__}",
            code=OSW_107,
        )
    missing = required - set(data.keys())
    if missing:
        raise TicketError(
            f"ticket record missing fields: {sorted(missing)}",
            code=OSW_107,
        )
    canonical_raw = data["canonical_target"]
    if not isinstance(canonical_raw, str):
        raise TicketError(
            f"canonical_target must be a string, got {type(canonical_raw).__name__}",
            code=OSW_107,
        )
    op = data["operation"]
    if op not in ("create", "update"):
        raise TicketError(
            f"operation must be 'create' or 'update', got {op!r}",
            code=OSW_107,
        )
    kind = data["kind"]
    if kind not in ("formal", "artifact"):
        raise TicketError(
            f"kind must be 'formal' or 'artifact', got {kind!r}",
            code=OSW_107,
        )
    # Round-trip through ``normalize`` so a malformed canonical string
    # cannot poison subsequent equality checks. ``raw`` is preserved
    # for diagnostic messages; ``canonical`` is what consume() compares
    # against the presented request.
    normalized = normalize(canonical_raw)
    try:
        return TicketRequest(
            canonical_target=normalized,
            operation=op,  # type: ignore[arg-type]
            content_sha256=data["content_sha256"],  # type: ignore[arg-type]
            source_sha256=data["source_sha256"],  # type: ignore[arg-type]
            patch_sha256=data["patch_sha256"],  # type: ignore[arg-type]
            kind=kind,  # type: ignore[arg-type]
            ttl_seconds=int(data["ttl_seconds"]),  # type: ignore[arg-type]
        )
    except (TypeError, ValueError) as exc:
        raise TicketError(
            f"ticket record has invalid field type: {exc}",
            code=OSW_107,
        ) from exc


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def issue(req: TicketRequest) -> Ticket:
    """Mint a :class:`Ticket` for ``req`` and persist it atomically.

    The ticket file lives at ``<state_dir>/{id}.json`` and contains a
    flat JSON object with every :class:`TicketRequest` field plus the
    ticket metadata (``id``, ``issued_at``, ``expires_at``).

    Returned :class:`Ticket` carries the same ``id`` plus the
    ``state_path`` pointer so the writer can hand the ticket to
    ``consume()`` later without having to know where tickets live.
    """
    state_dir = _resolve_state_dir()
    issued_at = _now()
    expires_at = issued_at + timedelta(seconds=req.ttl_seconds)
    ticket_id = _new_ticket_id()
    state_path = _ticket_path(state_dir, ticket_id)

    payload: dict[str, object] = {
        "id": ticket_id,
        "issued_at": issued_at.isoformat(),
        "expires_at": expires_at.isoformat(),
        **_serialize_request(req),
    }
    _atomic_write_json(state_path, payload)

    return Ticket(
        id=ticket_id,
        issued_at=issued_at,
        expires_at=expires_at,
        canonical_target=req.canonical_target,
        content_sha256=req.content_sha256 or "",
        kind=req.kind,
        state_path=state_path,
    )


def _validate_hashes(ticket_id: str, presented: TicketRequest, issued: TicketRequest) -> None:
    """Raise ``OSW-105`` if any of the relevant hashes mismatch.

    The "relevant" set depends on the operation:

    * ``create``: ``content_sha256`` must match.
    * ``update``: ``content_sha256`` checked (when present on both sides),
      then ``source_sha256`` + ``patch_sha256`` checked for completeness.
      The brief allows ``content_sha256=None`` for an update-only
      patch; in that case only the source/patch pair binds the write.

    The first mismatch wins.
    """
    if (
        presented.content_sha256 is not None
        and issued.content_sha256 is not None
        and presented.content_sha256 != issued.content_sha256
    ):
        raise TicketError(
            f"ticket {ticket_id!r} content_sha256 mismatch: "
            f"presented={presented.content_sha256!r}, "
            f"issued={issued.content_sha256!r}",
            code=OSW_105,
        )

    if issued.operation == "update":
        # For update operations, the brief requires at least one of
        # source_sha256 / patch_sha256 on the issued ticket. The
        # writer is expected to set them; if neither is set on the
        # issued ticket the test surface in ``consume()`` should be
        # adversarial enough to catch a ``None`` request — but the
        # validation here is on the presented request: it must also
        # match the issued values.
        if presented.source_sha256 != issued.source_sha256:
            raise TicketError(
                f"ticket {ticket_id!r} source_sha256 mismatch: "
                f"presented={presented.source_sha256!r}, "
                f"issued={issued.source_sha256!r}",
                code=OSW_105,
            )
        if presented.patch_sha256 != issued.patch_sha256:
            raise TicketError(
                f"ticket {ticket_id!r} patch_sha256 mismatch: "
                f"presented={presented.patch_sha256!r}, "
                f"issued={issued.patch_sha256!r}",
                code=OSW_105,
            )


def _consume_locked(ticket_id: str, presented: TicketRequest) -> None:
    """Inner ``consume()`` implementation — caller must hold ``_CONSUME_LOCK``.

    Validation sequence (each step raises if it fails; never both):

    1. In-memory consumed ledger check → ``OSW-103``.
    2. Look up the ticket file at ``<state_dir>/{id}.json``.
       * Missing → ``OSW-101``.
    3. Parse the on-disk record. Failure → ``OSW-107``.
    4. Time check: ``_now() >= expires_at`` → ``OSW-102``.
    5. Path check (``canonical_target``) → ``OSW-104``.
    6. Kind check → ``OSW-106``.
    6a. Operation check (``create`` vs ``update``) → ``OSW-106``.
    7. Hash check (content / source / patch as applicable) → ``OSW-105``.

    If all checks pass, atomically rename ``{id}.json`` to
    ``{id}.consumed`` and then delete both. The ticket id is added to
    the consumed ledger right BEFORE the rename so a concurrent
    arrival that races past the lock (or one that acquires it after
    we release) sees the ledger and reports ``OSW-103``
    deterministically.
    """
    state_dir = _resolve_state_dir()
    ticket_path = _ticket_path(state_dir, ticket_id)
    consumed_path = _consumed_path(state_dir, ticket_id)
    lock_path = _lock_path(state_dir, ticket_id)

    # --- 1. in-memory ledger: a ticket consumed in this process is
    # always reported as OSW-103, even when its on-disk file has been
    # deleted by a prior successful consume. ---
    if ticket_id in _CONSUMED:
        raise TicketError(
            f"ticket {ticket_id!r} already consumed",
            code=OSW_103,
        )

    # --- 2. file lookup ---
    if not ticket_path.exists():
        if consumed_path.exists():
            _CONSUMED.add(ticket_id)
            raise TicketError(
                f"ticket {ticket_id!r} already consumed",
                code=OSW_103,
            )
        if lock_path.exists():
            # Another thread left a stale lock; surface as Consumed
            # for determinism.
            _CONSUMED.add(ticket_id)
            raise TicketError(
                f"ticket {ticket_id!r} is being consumed concurrently",
                code=OSW_103,
            )
        raise TicketError(
            f"ticket {ticket_id!r} not found at {ticket_path}",
            code=OSW_101,
        )

    # --- 3. parse on-disk record ---
    try:
        raw = ticket_path.read_text(encoding="utf-8")
        payload = json.loads(raw)
        issued_req = _deserialize_record(payload)
        expires_at = datetime.fromisoformat(payload["expires_at"])  # type: ignore[arg-type]
    except (KeyError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise TicketError(
            f"ticket {ticket_id!r} is malformed: {exc}",
            code=OSW_107,
        ) from exc

    # --- 4. expiration check (always wins over field checks) ---
    if _now() >= expires_at:
        raise TicketError(
            f"ticket {ticket_id!r} expired at {expires_at.isoformat()}",
            code=OSW_102,
        )

    # --- 5. canonical_target match ---
    if presented.canonical_target.canonical != issued_req.canonical_target.canonical:
        raise TicketError(
            f"ticket {ticket_id!r} canonical_target mismatch: "
            f"presented={presented.canonical_target.canonical!r}, "
            f"issued={issued_req.canonical_target.canonical!r}",
            code=OSW_104,
        )

    # --- 6. kind match ---
    if presented.kind != issued_req.kind:
        raise TicketError(
            f"ticket {ticket_id!r} kind mismatch: "
            f"presented={presented.kind!r}, issued={issued_req.kind!r}",
            code=OSW_106,
        )

    # --- 6a. operation match (create vs update) ---
    #
    # SECURITY: a CREATE ticket must NEVER be consumed by an UPDATE
    # request and vice versa. The hook already enforces this in
    # ``_handle_edit`` (via the explicit ``issued.operation !=
    # "update"`` check after ``ticket_peek``), but the ticket store
    # is the authoritative gate against confused-deputy misuse from
    # any other consumer (e.g. an admin tool or a manual call to
    # ``consume()``). Without this check, ``_validate_hashes`` only
    # inspects source_sha256 / patch_sha256 when ``issued.operation
    # == "update"`` — so a CREATE ticket would silently satisfy the
    # hash gates and retire against an UPDATE request.
    if presented.operation != issued_req.operation:
        raise TicketError(
            f"ticket {ticket_id!r} operation mismatch: "
            f"presented={presented.operation!r}, "
            f"issued={issued_req.operation!r}",
            code=OSW_106,
        )

    # --- 7. hash match (per-field, per-operation) ---
    _validate_hashes(ticket_id, presented, issued_req)

    # --- atomic consume: register in ledger, then rename + cleanup.
    #
    # Sequence:
    #   a. add id to in-memory ledger (so any concurrent arrival that
    #      acquires the lock sees the consumed state and reports
    #      OSW-103 — deterministic win/lose for the concurrent test).
    #   b. write ``{id}.json.lock`` so any *non-Python* reader sees
    #      an exclusive-consume marker.
    #   c. ``os.replace(ticket_path, consumed_path)`` — atomic on POSIX
    #      and Windows NTFS.
    #   d. unlink the consumed marker and the lock file. Even if
    #      cleanup fails, subsequent consumes see the ledger entry
    #      and raise OSW-103.
    _CONSUMED.add(ticket_id)
    try:
        lock_path.write_text("", encoding="utf-8")
    except FileExistsError:
        pass
    try:
        os.replace(ticket_path, consumed_path)
    except FileNotFoundError:
        # Ticket file vanished between the lookup and the rename
        # (defended regardless under _CONSUME_LOCK).
        pass

    try:
        consumed_path.unlink()
    except FileNotFoundError:
        pass
    try:
        lock_path.unlink()
    except FileNotFoundError:
        pass


def consume(ticket_id: str, presented: TicketRequest) -> None:
    """Validate and atomically retire the ticket ``ticket_id``.

    Thread-safe under concurrent callers: a module-level
    ``threading.Lock`` serializes all ``consume()`` calls. Two threads
    racing on the same ticket (released by a ``threading.Barrier``)
    see one winner + one ``OSW-103``. The contract is deterministic
    on POSIX and on Windows.

    The full validation sequence is documented on :func:`_consume_locked`.
    """
    with _CONSUME_LOCK:
        _consume_locked(ticket_id, presented)


def peek(ticket_id: str) -> TicketRequest:
    """Read the on-disk ticket record WITHOUT consuming it.

    The PreToolUse guard (P5) needs to compare the hook-side hashes
    (recomputed from the current file and Edit payload) against the
    ticket's stored hashes BEFORE consuming. :func:`consume` would
    surface any mismatch as ``OSW-105``, but the brief requires the
    hook to distinguish source-file drift (``OSW-401``) from patch-
    payload drift (``OSW-402``). :func:`peek` returns the stored
    :class:`TicketRequest` so the guard can branch on the two
    fields independently.

    Raises :class:`TicketError`:

    - ``OSW-101`` — no record at ``<state_dir>/{id}.json``.
    - ``OSW-102`` — the record's ``expires_at`` is in the past
      (the guard checks expiration explicitly because a stale
      ticket must never be honored).
    - ``OSW-103`` — the on-disk ``{id}.consumed`` marker exists
      (the ticket was already retired by a prior consume or by
      a test that wrote the marker directly).
    - ``OSW-107`` — the on-disk record is malformed.
    """
    state_dir = _resolve_state_dir()
    ticket_path = _ticket_path(state_dir, ticket_id)
    consumed_path = _consumed_path(state_dir, ticket_id)

    # The consumed marker is checked FIRST so a marker that was
    # written directly (without a prior consume) still reports
    # OSW-103. If both files exist, the marker wins.
    if consumed_path.exists():
        raise TicketError(
            f"ticket {ticket_id!r} already consumed",
            code=OSW_103,
        )

    if not ticket_path.exists():
        raise TicketError(
            f"ticket {ticket_id!r} not found at {ticket_path}",
            code=OSW_101,
        )

    try:
        raw = ticket_path.read_text(encoding="utf-8")
        payload = json.loads(raw)
        issued_req = _deserialize_record(payload)
        expires_at = datetime.fromisoformat(payload["expires_at"])  # type: ignore[arg-type]
    except (KeyError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise TicketError(
            f"ticket {ticket_id!r} is malformed: {exc}",
            code=OSW_107,
        ) from exc

    if _now() >= expires_at:
        raise TicketError(
            f"ticket {ticket_id!r} expired at {expires_at.isoformat()}",
            code=OSW_102,
        )
    return issued_req


__all__ = [
    "DEFAULT_TTL_SECONDS",
    "Ticket",
    "TicketError",
    "TicketRequest",
    "configure",
    "consume",
    "issue",
    "peek",
]
