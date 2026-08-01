r"""Deterministic writer for obsidian-suite notes and artifacts.

Single source of truth for rendering, hashing, and ticket issuance for
``obsidian-suite`` writes. The writer is the only legitimate producer of
write tickets; the PreToolUse guard (P5) is the only legitimate consumer.

Per ``task-P4.2-brief.md`` and the plan:

- :func:`render_markdown` builds the rendered Markdown content + the
  typed DTO (:class:`FormalNote` or :class:`Artifact`).
- :func:`build` runs the full pipeline: render → hash → issue ticket.
  For ``create``, the ticket is bound to ``content_sha256``; for
  ``update``, it is bound to ``source_sha256`` + ``patch_sha256`` +
  ``content_sha256``. ``dry_run=True`` returns the same shape WITHOUT
  persisting a consumable ticket and WITHOUT touching the vault.
- The writer never calls :func:`os.replace` on a vault note. Updates
  are deferred to Claude Code's :func:`Edit` tool after the guard
  validates the unchanged source.
- Filename = ``YYYY-MM-DD-{slug}.md``. Slug = ``unicodedata.normalize(
  "NFKC", title).casefold()`` then ``re.sub(r"[^a-z0-9\\u4e00-\\u9fff\
  -]+", "-", slug).strip("-")[:64]``.
- ``valid_until`` default = ``created + 90 days`` for new formal notes.
- For ``artifact`` writes, ``artifact_target`` is mandatory and ends up
  in the rendered artifact frontmatter's ``target:`` field; invalid
  Windows filename characters raise ``OSW-201`` (re-raised from
  :mod:`hooks.lib.frontmatter`).

Diagnostic codes owned by this module (in :class:`WriterError.code`):

- ``OSW-201`` — invalid filename characters in ``artifact_target``
  (re-raised from the frontmatter layer; ``OSW-201`` is also exposed
  here as a constant for callers that want to branch on it without
  importing the frontmatter module).
- ``OSW-202`` — same-name conflict on create (a file already exists at
  the resolved canonical target).
- ``OSW-205`` — source hash conflict on update (the presented
  ``source_sha256`` does not match the current source on disk).

Public surface (exact contract from the brief):

.. code-block:: python

    @dataclass(frozen=True)
    class WriteRequest:
        title: str
        body: str
        tags: tuple[str, ...]
        source: str
        note_type: Literal["formal", "artifact"]
        destination_intent: Literal[
            "inbox_unprocessed", "inbox_processed", "pending_review",
            "resources", "areas", "projects", "archive", "explicit",
        ]
        explicit_target: str | None = None
        valid_until: date | None = None
        artifact_kind: str | None = None
        artifact_target: str | None = None
        source_sha256: str | None = None
        dry_run: bool = False

    @dataclass(frozen=True)
    class WriteResult:
        canonical_target: CanonicalPath
        content: str
        content_sha256: str
        ticket: Ticket
        dry_run: bool

    def configure_writer(*, vault_root, ticket_store_state, clock=utcnow): ...
    def build(req: WriteRequest) -> WriteResult: ...
    def render_markdown(req: WriteRequest) -> tuple[str, FormalNote | Artifact]: ...
"""

from __future__ import annotations

import hashlib
import os
import re
import sys
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Final, Literal

# Re-exported for callers that want the writer's public surface without
# also importing the frontmatter / canonical_path modules.
from hooks.lib.canonical_path import (
    CanonicalPath,
    configure_vault_root,
    normalize,
)
from hooks.lib.frontmatter import (
    INVALID_FILENAME_CHARS,
    OSW_201,
    VALID_UNTIL_DEFAULT_DAYS,
    Artifact,
    FormalNote,
    render_artifact,
    render_formal,
    validate_artifact,
)
from hooks.lib.ticket_store import (
    DEFAULT_TTL_SECONDS,
    Ticket,
    TicketRequest,
    issue,
)
from hooks.lib.ticket_store import (
    configure as configure_ticket_store,
)

# ---------------------------------------------------------------------------
# Diagnostic codes owned by the writer module
# ---------------------------------------------------------------------------

#: Same-name conflict on create (path uniqueness violation).
OSW_202: Final = "OSW-202"

#: Source hash conflict on update (caller's snapshot stale).
OSW_205: Final = "OSW-205"

#: Source file does not exist for an update.
OSW_206: Final = "OSW-206"

#: Writer configuration has not been initialized.
OSW_207: Final = "OSW-207"

#: Title normalization produced an empty filename slug.
OSW_208: Final = "OSW-208"

#: Destination intent is not supported.
OSW_209: Final = "OSW-209"

#: Note type is not supported.
OSW_210: Final = "OSW-210"

#: Artifact write is missing artifact_kind or artifact_target.
OSW_211: Final = "OSW-211"

#: Explicit destination is missing explicit_target.
OSW_212: Final = "OSW-212"

# ---------------------------------------------------------------------------
# Module-level constants
# ---------------------------------------------------------------------------

#: CJK Unified Ideographs range — characters in this range survive the
#: slug regex (per the brief).
_CJK_RANGE: Final[str] = "一-鿿"

#: Slug regex — keeps ASCII lowercase, digits, CJK Unified Ideographs,
#: and hyphens; everything else collapses to a single ``-``.
_SLUG_REGEX: Final[re.Pattern[str]] = re.compile(rf"[^a-z0-9{_CJK_RANGE}\-]+")

#: Max slug length per the brief.
_SLUG_MAX_LEN: Final[int] = 64

#: File extension for rendered notes / artifacts.
_EXTENSION: Final[str] = ".md"

#: Mapping from ``destination_intent`` to vault-relative directory.
_DESTINATION_DIRS: Final[dict[str, str]] = {
    "inbox_unprocessed": "00-Inbox/unprocessed",
    "inbox_processed": "00-Inbox/processed",
    "pending_review": "00-Inbox/pending-review",
    "resources": "30-Resources",
    "areas": "20-Areas",
    "projects": "10-Projects",
    "archive": "40-Archive",
}


#: Module-level clock; tests can monkeypatch via :func:`configure_writer`.
def _default_clock() -> datetime:
    return datetime.now(timezone.utc)


_CLOCK: Callable[[], datetime] = _default_clock

#: Module-level vault root (set by :func:`configure_writer`).
_VAULT_ROOT: Path | None = None


#: Re-exported default UTC clock.
def utcnow() -> datetime:
    """Default clock — ``datetime.now(timezone.utc)``."""
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Public DTOs
# ---------------------------------------------------------------------------

DestinationIntentT = Literal[
    "inbox_unprocessed",
    "inbox_processed",
    "pending_review",
    "resources",
    "areas",
    "projects",
    "archive",
    "explicit",
]

NoteTypeT = Literal["formal", "artifact"]


@dataclass(frozen=True)
class WriteRequest:
    """A request to render and issue a ticket for a vault write.

    Fields are exactly the contract pinned by ``task-P4.2-brief.md``:
    ``title`` / ``body`` / ``tags`` / ``source`` / ``note_type`` /
    ``destination_intent`` / ``explicit_target`` (used only when
    ``destination_intent == "explicit"``) / ``valid_until`` (formal
    notes only; default = ``created + 90 days``) / ``artifact_kind``
    (artifact writes only) / ``artifact_target`` (artifact writes only)
    / ``source_sha256`` (update writes only) / ``dry_run`` (default
    ``False``).
    """

    title: str
    body: str
    tags: tuple[str, ...]
    source: str
    note_type: NoteTypeT
    destination_intent: DestinationIntentT
    explicit_target: str | None = None
    valid_until: date | None = None
    artifact_kind: str | None = None
    artifact_target: str | None = None
    source_sha256: str | None = None
    dry_run: bool = False


@dataclass(frozen=True)
class WriteResult:
    """The result of a successful :func:`build`.

    For ``dry_run=True``, the embedded :class:`Ticket` is a synthetic
    non-persisted object whose ``state_path`` does NOT exist on disk.
    The ticket id is still a valid string (so callers can log /
    correlate it), but :func:`hooks.lib.ticket_store.consume` will
    raise ``OSW-101`` if presented with it.
    """

    canonical_target: CanonicalPath
    content: str
    content_sha256: str
    ticket: Ticket
    dry_run: bool


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class WriterError(Exception):
    """Raised by :func:`build` / :func:`render_markdown` for any failure.

    Attributes:
        code: Machine-readable diagnostic code. Callers branch on this
            attribute, not the message.
    """

    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def configure_writer(
    *,
    vault_root: Path,
    ticket_store_state: Path,
    clock: Callable[[], datetime] = utcnow,
) -> None:
    """Configure the writer for use.

    - ``vault_root`` — absolute :class:`Path` to the Obsidian vault.
      Passed through to :mod:`hooks.lib.canonical_path`.
    - ``ticket_store_state`` — directory used by the ticket store.
    - ``clock`` — callable returning the current UTC time; defaults to
      :func:`utcnow`. Tests can inject a fixed clock to make
      timestamps deterministic.

    Idempotent: safe to call multiple times.
    """
    global _VAULT_ROOT, _CLOCK
    if not isinstance(vault_root, Path):
        raise TypeError(f"vault_root must be a pathlib.Path, got {type(vault_root).__name__}")
    if not vault_root.is_absolute():
        raise ValueError(f"vault_root must be absolute, got {vault_root!r}")
    _VAULT_ROOT = vault_root
    configure_vault_root(vault_root)
    configure_ticket_store(ticket_store_state)
    _CLOCK = clock


def _vault_root() -> Path:
    """Return the configured vault root or raise :class:`WriterError`."""
    if _VAULT_ROOT is None:
        raise WriterError(
            "writer not configured: call configure_writer(vault_root=...) first",
            code=OSW_207,
        )
    return _VAULT_ROOT


def _today() -> date:
    """Return the current UTC date derived from the configured clock."""
    return _CLOCK().astimezone(timezone.utc).date()


# ---------------------------------------------------------------------------
# Slug + filename helpers
# ---------------------------------------------------------------------------


def _slug(title: str) -> str:
    """Derive the filename slug from ``title`` per the brief.

    Pipeline: ``unicodedata.normalize("NFKC", title).casefold()`` →
    ``re.sub(r"[^a-z0-9\\u4e00-\\u9fff\\-]+", "-", ...)`` →
    ``.strip("-")`` → ``[:64]``.
    """
    folded = unicodedata.normalize("NFKC", title).casefold()
    slug = _SLUG_REGEX.sub("-", folded).strip("-")[:_SLUG_MAX_LEN]
    return slug


def _render_filename(title: str, today: date | None = None) -> str:
    """Render the note filename ``YYYY-MM-DD-{slug}.md``."""
    if today is None:
        today = _today()
    slug = _slug(title)
    if not slug:
        raise WriterError(
            f"title {title!r} produces an empty slug after normalization; "
            "supply a title with at least one alphanumeric or CJK character",
            code=OSW_208,
        )
    return f"{today.isoformat()}-{slug}{_EXTENSION}"


def _resolve_directory(req: WriteRequest) -> str:
    """Resolve the vault-relative directory from ``destination_intent``.

    For ``explicit``, returns the normalized form of ``explicit_target``
    with backslashes converted to forward slashes and ``.`` / ``..``
    segments collapsed.
    """
    if req.destination_intent == "explicit":
        if not req.explicit_target:
            raise WriterError(
                "explicit_target is required when destination_intent='explicit'",
                code=OSW_212,
            )
        # Normalize separators; ``normalize`` collapses ``.``/``..`` too.
        return normalize(req.explicit_target).canonical
    directory = _DESTINATION_DIRS.get(req.destination_intent)
    if directory is None:
        raise WriterError(
            f"unknown destination_intent: {req.destination_intent!r}",
            code=OSW_209,
        )
    return directory


def _resolve_canonical_target(req: WriteRequest) -> CanonicalPath:
    """Compute the vault-relative canonical target for ``req``."""
    directory = _resolve_directory(req)
    filename = _render_filename(req.title)
    # Build the absolute path through the vault root so symlink-aware
    # resolution can normalize. Then convert to a vault-relative POSIX
    # path for the canonical form.
    vault = _vault_root()
    # Use os.path.join for platform-aware path construction; then normalize
    # separators in the final form.
    abs_path = (vault / directory / filename).resolve()
    rel = abs_path.relative_to(vault.resolve())
    # Always forward-slash + casefold on Windows (matches normalize()).
    canonical_rel = str(rel).replace("\\", "/")
    if _IS_WINDOWS:
        canonical_rel = canonical_rel.casefold()
    return CanonicalPath(raw=str(rel), canonical=canonical_rel)


_IS_WINDOWS: bool = False  # set in _init_module() below


def _init_module() -> None:
    """Initialize platform-dependent module constants."""
    global _IS_WINDOWS
    _IS_WINDOWS = sys.platform == "win32"


_init_module()


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def _build_formal_dto(req: WriteRequest) -> FormalNote:
    """Build a :class:`FormalNote` from ``req`` with sensible defaults."""
    today = _today()
    valid_until = req.valid_until or (today + timedelta(days=VALID_UNTIL_DEFAULT_DAYS))
    # written_by defaults to the writer's own signature; callers may
    # embed the actual author via tags / body. The brief does not pin
    # a default; "obsidian-suite:writing" is the canonical author for
    # the writing skill's output.
    return FormalNote(
        title=req.title,
        created=today,
        updated=today,
        tags=tuple(req.tags),
        source=req.source,
        status="draft",
        okm="dated",
        valid_until=valid_until,
        confidence="medium",
        written_by="obsidian-suite:writing",
    )


def _build_artifact_dto(req: WriteRequest) -> Artifact:
    """Build an :class:`Artifact` from ``req``."""
    if not req.artifact_kind:
        raise WriterError(
            "artifact_kind is required when note_type='artifact'",
            code=OSW_211,
        )
    if not req.artifact_target:
        raise WriterError(
            "artifact_target is required when note_type='artifact'",
            code=OSW_211,
        )
    today = _today()
    # validate_artifact raises FrontmatterError(OSW-201) on invalid
    # filename characters in target — let it propagate.
    try:
        return validate_artifact(
            {
                "artifact": "obsidian-suite",
                "kind": req.artifact_kind,
                "target": req.artifact_target,
                "created": today.isoformat(),
            }
        )
    except Exception as exc:  # FrontmatterError; re-raise as WriterError
        # Preserve the diagnostic code; only rewrap if it has one.
        code = getattr(exc, "code", OSW_211)
        raise WriterError(str(exc), code=code) from exc


def render_markdown(req: WriteRequest) -> tuple[str, FormalNote | Artifact]:
    """Render the Markdown content + the typed DTO for ``req``.

    For ``note_type="formal"`` the DTO is :class:`FormalNote`; for
    ``note_type="artifact"`` the DTO is :class:`Artifact`.

    Raises :class:`WriterError`:

    - ``OSW-201`` — invalid filename characters in ``artifact_target``
      (re-raised from :mod:`hooks.lib.frontmatter`).
    - ``OSW-210`` — unsupported ``note_type``.
    - ``OSW-211`` — missing ``artifact_kind`` or ``artifact_target``.
    """
    if req.note_type == "formal":
        note = _build_formal_dto(req)
        content = render_formal(note, req.body)
        return content, note
    if req.note_type == "artifact":
        artifact = _build_artifact_dto(req)
        content = render_artifact(artifact, req.body)
        return content, artifact
    raise WriterError(
        f"unknown note_type: {req.note_type!r}",
        code=OSW_210,
    )


# ---------------------------------------------------------------------------
# Hashing helpers
# ---------------------------------------------------------------------------


def _sha256(text: str) -> str:
    """Return the SHA-256 hex digest of ``text``."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _patch_sha256(old: str, new: str) -> str:
    """Hash an Edit patch payload ``old\\0new`` deterministically.

    The NUL separator is chosen because it cannot appear in a
    well-formed Markdown body (and is not meaningful as content); using
    it makes the patch payload unambiguous when concatenated.
    """
    return _sha256(f"{old}\x00{new}")


# ---------------------------------------------------------------------------
# Update source validation
# ---------------------------------------------------------------------------


def _read_source(absolute_path: Path) -> str:
    """Read the source file at ``absolute_path`` or raise OSW-206."""
    if not absolute_path.exists():
        raise WriterError(
            f"source file does not exist at {absolute_path}",
            code=OSW_206,
        )
    return absolute_path.read_text(encoding="utf-8")


def _check_source_hash(req: WriteRequest, absolute_path: Path) -> str:
    """Validate the caller's source_sha256 against the actual file content.

    Returns the actual source content. Raises :class:`WriterError`
    with code ``OSW-205`` if the presented ``source_sha256`` is stale
    (i.e. the file has been modified since the caller took its
    snapshot).
    """
    actual_content = _read_source(absolute_path)
    if req.source_sha256 is None:
        # Caller did not present a source_sha256 for an update; the
        # brief explicitly says the writer is expected to set it, but
        # we surface a clear diagnostic if it is missing.
        raise WriterError(
            "source_sha256 is required for update requests",
            code=OSW_205,
        )
    actual_sha = _sha256(actual_content)
    if actual_sha != req.source_sha256:
        raise WriterError(
            f"source hash conflict: presented={req.source_sha256!r}, actual={actual_sha!r}",
            code=OSW_205,
        )
    return actual_content


# ---------------------------------------------------------------------------
# Ticket issuance
# ---------------------------------------------------------------------------


def _issue_create_ticket(
    *,
    canonical_target: CanonicalPath,
    content_sha256: str,
    kind: Literal["formal", "artifact"],
) -> Ticket:
    """Issue a CREATE ticket bound to ``content_sha256``."""
    req = TicketRequest(
        canonical_target=canonical_target,
        operation="create",
        content_sha256=content_sha256,
        source_sha256=None,
        patch_sha256=None,
        kind=kind,
        ttl_seconds=DEFAULT_TTL_SECONDS,
    )
    return issue(req)


def _issue_update_ticket(
    *,
    canonical_target: CanonicalPath,
    content_sha256: str,
    source_sha256: str,
    patch_sha256: str,
    kind: Literal["formal", "artifact"],
) -> Ticket:
    """Issue an UPDATE ticket bound to source / patch / content hashes."""
    req = TicketRequest(
        canonical_target=canonical_target,
        operation="update",
        content_sha256=content_sha256,
        source_sha256=source_sha256,
        patch_sha256=patch_sha256,
        kind=kind,
        ttl_seconds=DEFAULT_TTL_SECONDS,
    )
    return issue(req)


def _dry_run_ticket(
    *,
    canonical_target: CanonicalPath,
    content_sha256: str,
    kind: Literal["formal", "artifact"],
) -> Ticket:
    """Build a synthetic non-persisted :class:`Ticket` for a dry-run build.

    The returned ticket has a well-formed ``id`` (so callers can log
    / correlate it) but its ``state_path`` does NOT exist on disk; a
    subsequent ``consume()`` raises ``OSW-101``.
    """
    state_dir = _resolve_dry_run_state_dir()
    # Use a path inside the configured ticket state dir but with a name
    # that does not exist. The leading "dry-run-" prefix keeps it
    # obviously synthetic.
    synthetic_id = f"dry-run-{content_sha256[:16]}"
    state_path = state_dir / f"{synthetic_id}.json"
    now = _CLOCK()
    return Ticket(
        id=synthetic_id,
        issued_at=now,
        expires_at=now + timedelta(seconds=DEFAULT_TTL_SECONDS),
        canonical_target=canonical_target,
        content_sha256=content_sha256,
        kind=kind,
        state_path=state_path,
    )


def _resolve_dry_run_state_dir() -> Path:
    """Return the ticket-store state directory used for synthetic paths.

    Falls back to a sentinel inside the configured vault root when the
    ticket store has not been configured yet (defensive; tests always
    configure both up front).
    """
    try:
        from hooks.lib import ticket_store as _ts

        return _ts._resolve_state_dir()  # type: ignore[attr-defined]
    except (ImportError, AttributeError):
        # Final fallback: a sentinel inside the vault root. The path
        # will not exist; that's the whole point.
        vault = _vault_root()
        return vault / ".dry-run-tickets"


# ---------------------------------------------------------------------------
# Top-level pipeline
# ---------------------------------------------------------------------------


def build(req: WriteRequest) -> WriteResult:
    """Render, hash, and issue a write ticket for ``req``.

    For ``create`` requests, the canonical target must not already
    contain a file (otherwise ``OSW-202``). For ``update`` requests,
    the source file MUST exist (otherwise ``OSW-206``) and its
    sha256 MUST match ``req.source_sha256`` (otherwise ``OSW-205``).

    For ``dry_run=True``, the rendered content is returned with a
    synthetic ticket whose ``state_path`` does NOT exist on disk; no
    ticket is persisted and the vault is not touched.
    """
    # 1. Render the Markdown content + DTO. This validates required
    #    fields and frontmatter schema (raising OSW-201 for invalid
    #    artifact_target chars).
    content, _dto = render_markdown(req)

    # 2. Resolve the canonical target.
    canonical_target = _resolve_canonical_target(req)

    # 3. Compute the content hash.
    content_sha256 = _sha256(content)

    # 4. Branch on operation.
    absolute_target = _vault_root() / canonical_target.canonical.replace("/", os.sep)

    if req.dry_run:
        # Dry-run: return a synthetic ticket; do not persist.
        ticket = _dry_run_ticket(
            canonical_target=canonical_target,
            content_sha256=content_sha256,
            kind=req.note_type,  # type: ignore[arg-type]
        )
        return WriteResult(
            canonical_target=canonical_target,
            content=content,
            content_sha256=content_sha256,
            ticket=ticket,
            dry_run=True,
        )

    # Non-dry-run: enforce path uniqueness for create; validate the
    # source hash for update; then issue the appropriate ticket.
    # Determine the operation from the presence of source_sha256.
    is_update = req.source_sha256 is not None
    if is_update:
        actual_source = _check_source_hash(req, absolute_target)
        # Build the Edit patch payload: old = current source,
        # new = rendered content. patch_sha256 binds the writer to
        # the exact patch the guard will validate.
        patch_sha = _patch_sha256(actual_source, content)
        ticket = _issue_update_ticket(
            canonical_target=canonical_target,
            content_sha256=content_sha256,
            source_sha256=req.source_sha256,
            patch_sha256=patch_sha,
            kind=req.note_type,  # type: ignore[arg-type]
        )
    else:
        if absolute_target.exists():
            raise WriterError(
                f"path uniqueness: a file already exists at {canonical_target.canonical!r}",
                code=OSW_202,
            )
        ticket = _issue_create_ticket(
            canonical_target=canonical_target,
            content_sha256=content_sha256,
            kind=req.note_type,  # type: ignore[arg-type]
        )

    return WriteResult(
        canonical_target=canonical_target,
        content=content,
        content_sha256=content_sha256,
        ticket=ticket,
        dry_run=False,
    )


__all__ = [
    "DestinationIntentT",
    "INVALID_FILENAME_CHARS",
    "NoteTypeT",
    "OSW_201",
    "OSW_202",
    "OSW_205",
    "OSW_206",
    "OSW_207",
    "OSW_208",
    "OSW_209",
    "OSW_210",
    "OSW_211",
    "OSW_212",
    "VALID_UNTIL_DEFAULT_DAYS",
    "WriteRequest",
    "WriteResult",
    "WriterError",
    "build",
    "configure_writer",
    "render_markdown",
    "utcnow",
]
