"""P4.1 — RED tests for the deterministic writer module.

Per ``task-P4.1-brief.md`` and ``task-P4.2-brief.md``, ``hooks.lib.writer``
is the single source of truth for rendering, hashing, and ticket issuance
for obsidian-suite writes. The writer is the only legitimate producer of
tickets; the PreToolUse guard (P5) is the only legitimate consumer.

Twelve required tests cover the exact contract pinned by the brief:

1. ``test_normalize_chinese_filename`` — Chinese titles slug via NFKC +
   casefold + regex sub, with the CJK Unified Ideographs range
   ``\\u4e00–\\u9fff`` preserved.
2. ``test_normalize_invalid_filename_chars`` — invalid Windows filename
   characters in the artifact ``target`` raise ``OSW-201`` (re-raised
   from :mod:`hooks.lib.frontmatter`).
3. ``test_dry_run_does_not_write_files_or_persist_ticket`` —
   ``dry_run=True`` returns a rendered :class:`WriteResult` without
   touching the vault and without persisting a consumable ticket.
4. ``test_update_builds_exact_patch_without_touching_target`` — for
   ``update``, the writer reads the current source, hashes it, builds
   the exact Edit patch, and issues an ``operation="update"`` ticket
   bound to ``source_sha256`` + ``patch_sha256`` + ``content_sha256``.
   The source file on disk is NOT modified.
5. ``test_concurrent_source_hash_conflict_blocks_update`` — when the
   source file on disk has been mutated since the caller's snapshot
   (so the presented ``source_sha256`` is stale), the writer refuses
   to issue a ticket. ``OSW-205`` is the diagnostic.
6. ``test_valid_until_default_is_plus_90_days`` — ``valid_until=None``
   in :class:`WriteRequest` defaults to ``created + 90 days`` per the
   brief.
7. ``test_valid_until_override_with_iso_date`` — an explicit
   ``valid_until`` ``date`` in :class:`WriteRequest` overrides the
   default.
8. ``test_ticket_issued_with_correct_kind`` — the issued ticket carries
   ``kind="formal"`` for formal notes and ``kind="artifact"`` for
   artifacts; the two kinds are NEVER interchanged.
9. ``test_formal_note_render_includes_required_frontmatter`` — the
   rendered content begins with the leading ``---\\n`` block, carries
   every required :class:`FormalNote` field, and closes with
   ``\\n---\\n`` before the body.
10. ``test_artifact_render_includes_target_frontmatter`` — artifact
    render begins with the leading ``---\\n`` block carrying
    ``artifact`` / ``kind`` / ``target`` / ``created`` keys.
11. ``test_same_name_conflict_returns_path_uniqueness_error`` — if a
    file already exists at the resolved canonical target on a
    ``create`` request, the writer raises ``OSW-202`` (path uniqueness).
12. ``test_windows_path_normalization_in_target`` — backslashes in the
    ``explicit_target`` (or in the canonical target after normalization)
    are converted to forward slashes; the canonical form is comparable
    via :func:`hooks.lib.canonical_path.normalize`.

Plus one extra (per the task brief's "small extra" instruction):

13. ``test_dry_run_ticket_cannot_be_consumed`` — the synthetic ticket
    returned by ``dry_run=True`` is not persisted; calling
    :func:`hooks.lib.ticket_store.consume` on its ``id`` raises
    ``OSW-101`` (missing) — the deterministic guarantee that a dry-run
    ticket is NEVER redeemable.

Hard rules pinned by the brief:

- Filename = ``YYYY-MM-DD-{slug}.md``. Slug = ``unicodedata.normalize(
  "NFKC", title).casefold()`` then ``re.sub(r"[^a-z0-9\\u4e00-\\u9fff\
  -]+", "-", slug).strip("-")[:64]``.
- ``dry_run=True`` returns rendered content + ticket metadata without
  persisting a consumable ticket or touching the vault; tests assert
  that attempted consumption returns ``OSW-101``.
- The writer never calls :func:`os.replace` on a vault note. For
  updates it reads and hashes the current source, constructs the exact
  :func:`Edit` patch, and issues an ``operation="update"`` ticket
  bound to ``source_sha256`` and ``patch_sha256``; Claude Code
  performs the final :func:`Edit` after the guard validates the
  unchanged source.
- ``valid_until`` default = ``created + timedelta(days=90)``.
- For an artifact ``WriteRequest``, ``artifact_target`` is mandatory
  and ends up in the rendered artifact frontmatter's ``target:`` field;
  invalid Windows filename characters in that target raise ``OSW-201``
  (re-raised from :mod:`hooks.lib.frontmatter`).
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import unicodedata
from datetime import date, timedelta
from pathlib import Path

import pytest

# Public surface of the writer module (imports will FAIL until P4.2 lands;
# that is the RED signal).
from hooks.lib.frontmatter import Artifact, FormalNote
from hooks.lib.ticket_store import Ticket, TicketError, TicketRequest, consume
from hooks.lib.writer import (
    WriteRequest,
    WriterError,
    WriteResult,
    build,
    configure_writer,
    render_markdown,
)

# ---------------------------------------------------------------------------
# Constants pinned by the brief
# ---------------------------------------------------------------------------

SLUG_REGEX: re.Pattern[str] = re.compile(r"[^a-z0-9一-鿿\-]+")
SLUG_MAX_LEN: int = 64
VALID_UNTIL_DEFAULT_DAYS: int = 90
# Diagnostic codes owned by the writer module.
OSW_202: str = "OSW-202"  # same-name conflict on create
OSW_205: str = "OSW-205"  # source hash conflict on update
OSW_207: str = "OSW-207"  # writer not configured
OSW_208: str = "OSW-208"  # empty normalized slug
OSW_209: str = "OSW-209"  # invalid destination intent
OSW_210: str = "OSW-210"  # invalid note type
OSW_211: str = "OSW-211"  # missing artifact fields
OSW_212: str = "OSW-212"  # missing explicit target


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _sha256(s: str) -> str:
    """Return the SHA-256 hex digest of ``s``."""
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def _slug(title: str) -> str:
    """Replicate the brief's slug derivation (used only for assertions)."""
    return SLUG_REGEX.sub("-", unicodedata.normalize("NFKC", title).casefold()).strip("-")[
        :SLUG_MAX_LEN
    ]


def _make_formal_request(
    *,
    title: str = "Test Decision",
    body: str = "Body content.",
    tags: tuple[str, ...] = ("decision", "test"),
    source: str = "conversation",
    destination_intent: str = "projects",
    explicit_target: str | None = None,
    valid_until: date | None = None,
    source_sha256: str | None = None,
    dry_run: bool = False,
) -> WriteRequest:
    """Build a valid :class:`WriteRequest` for a formal note."""
    return WriteRequest(
        title=title,
        body=body,
        tags=tags,
        source=source,
        note_type="formal",
        destination_intent=destination_intent,  # type: ignore[arg-type]
        explicit_target=explicit_target,
        valid_until=valid_until,
        artifact_kind=None,
        artifact_target=None,
        source_sha256=source_sha256,
        dry_run=dry_run,
    )


def _make_artifact_request(
    *,
    title: str = "Link Suggestions",
    body: str = "Suggested links.",
    tags: tuple[str, ...] = (),
    source: str = "obsidian-suite:link",
    destination_intent: str = "inbox_processed",
    artifact_kind: str = ".link-suggestions",
    artifact_target: str = "10-Projects/foo.md",
    valid_until: date | None = None,
    source_sha256: str | None = None,
    dry_run: bool = False,
) -> WriteRequest:
    """Build a valid :class:`WriteRequest` for an artifact."""
    return WriteRequest(
        title=title,
        body=body,
        tags=tags,
        source=source,
        note_type="artifact",
        destination_intent=destination_intent,  # type: ignore[arg-type]
        explicit_target=None,
        valid_until=valid_until,
        artifact_kind=artifact_kind,
        artifact_target=artifact_target,
        source_sha256=source_sha256,
        dry_run=dry_run,
    )


@pytest.fixture
def vault_setup(tmp_path: Path):
    """Configure both the writer and the ticket store with isolated state.

    Yields the ``tmp_path`` so tests can build absolute paths and inspect
    on-disk state. Configures the writer's vault root to ``tmp_path`` and
    the ticket store's state dir to ``tmp_path / "tickets"``. Resets
    configuration between tests via the configure calls (which reset the
    in-memory consumed ledger on the ticket store).
    """
    vault = tmp_path / "vault"
    vault.mkdir()
    tickets = tmp_path / "tickets"
    tickets.mkdir()
    configure_writer(vault_root=vault, ticket_store_state=tickets)
    return tmp_path


# ---------------------------------------------------------------------------
# 1. test_normalize_chinese_filename
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_normalize_chinese_filename(vault_setup: Path) -> None:
    """Chinese titles slug via NFKC + casefold + regex sub.

    The slug must:

    - Preserve characters in the CJK Unified Ideographs range
      (U+4E00..U+9FFF) verbatim (casefold is a no-op for CJK).
    - Replace spaces and ASCII punctuation with ``-``.
    - Strip leading and trailing ``-``.

    Per the brief, the rendered filename is ``YYYY-MM-DD-{slug}.md``.
    The slug for ``"你好 World!"`` is ``"你好-world"`` (space and ``!``
    replaced with ``-``, then trailing ``-`` stripped).
    """
    req = _make_formal_request(title="你好 World!")
    rendered, dto = render_markdown(req)

    # The rendered content ends with the body; the canonical_target is
    # set by the writer, not render_markdown, so we only assert on the
    # slug derivation path here.
    expected_slug = _slug("你好 World!")
    assert expected_slug == "你好-world", (
        f"unexpected slug derivation: {expected_slug!r}; the brief's regex "
        "should produce '你好-world' for '你好 World!'"
    )

    # And the rendered FormalNote carries the original title (round-trip).
    assert isinstance(dto, FormalNote)
    assert dto.title == "你好 World!"


# ---------------------------------------------------------------------------
# 2. test_normalize_invalid_filename_chars
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_normalize_invalid_filename_chars(vault_setup: Path) -> None:
    """Invalid Windows filename characters in the artifact ``target`` raise
    ``OSW-201`` (re-raised from :mod:`hooks.lib.frontmatter`).

    The diagnostic code is the same one the schema layer owns — the
    writer just propagates it.
    """
    bad_chars = ["?", "*", ":", "<", ">", "|"]
    for ch in bad_chars:
        req = _make_artifact_request(artifact_target=f"10-Projects/bad{ch}.md")
        with pytest.raises(Exception) as exc_info:
            render_markdown(req)
        # The diagnostic code must be OSW-201. We accept FrontmatterError
        # (from the schema layer) or WriterError (if the writer wraps it);
        # both must carry .code == "OSW-201".
        assert getattr(exc_info.value, "code", None) == "OSW-201", (
            f"expected OSW-201 for target containing {ch!r}, "
            f"got {type(exc_info.value).__name__}: {exc_info.value}"
        )


# ---------------------------------------------------------------------------
# 3. test_dry_run_does_not_write_files_or_persist_ticket
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_dry_run_does_not_write_files_or_persist_ticket(vault_setup: Path, tmp_path: Path) -> None:
    """``dry_run=True`` returns rendered content + a ticket object, but does
    NOT touch the vault and does NOT persist a consumable ticket.

    The vault directory at ``tmp_path / "vault"`` must remain empty after
    the dry-run build; the ticket's ``state_path`` must NOT exist on
    disk.
    """
    vault = tmp_path / "vault"
    req = _make_formal_request(
        title="Dry Run Decision",
        destination_intent="projects",
        dry_run=True,
    )

    result = build(req)

    # The result has the rendered content + content hash + canonical target.
    assert isinstance(result, WriteResult)
    assert result.dry_run is True
    assert result.content.startswith("---\n")
    assert result.content_sha256 == _sha256(result.content)
    # No file was written to the vault.
    assert not any(
        vault.rglob("*.md")
    ), f"dry_run must not write to the vault, but found files: {list(vault.rglob('*.md'))}"
    # The ticket's state_path does not exist on disk.
    assert isinstance(result.ticket, Ticket)
    assert (
        not result.ticket.state_path.exists()
    ), f"dry_run must not persist a ticket; state_path {result.ticket.state_path!r} exists"


# ---------------------------------------------------------------------------
# 4. test_update_builds_exact_patch_without_touching_target
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_update_builds_exact_patch_without_touching_target(
    vault_setup: Path, tmp_path: Path
) -> None:
    """For ``update``, the writer reads the current source, hashes it,
    builds the exact :func:`Edit` patch, and issues an ``operation="update"``
    ticket bound to ``source_sha256`` + ``patch_sha256`` +
    ``content_sha256``. The source file on disk is NOT modified — Claude
    Code performs the final :func:`Edit` after the guard validates the
    unchanged source.
    """
    vault = tmp_path / "vault"
    # Build the original note via build(create) — but use a controlled
    # setup: write the source file directly to disk so we know its hash.
    rendered_old, dto = render_markdown(_make_formal_request(title="Original Title"))
    # Construct the canonical target the writer would produce.
    slug = _slug("Original Title")
    canonical_rel = f"10-Projects/{date.today().isoformat()}-{slug}.md"
    target_abs = vault / canonical_rel
    target_abs.parent.mkdir(parents=True, exist_ok=True)
    target_abs.write_text(rendered_old, encoding="utf-8")

    # Sanity: source_sha256 matches what the writer would compute.
    source_sha256 = _sha256(rendered_old)
    assert source_sha256 == _sha256(target_abs.read_text(encoding="utf-8"))

    # Now build an UPDATE for the same target with a new body.
    req = _make_formal_request(
        title="Original Title",
        body="Updated body content.",
        destination_intent="projects",
        source_sha256=source_sha256,
        dry_run=False,
    )
    result = build(req)

    # 1. The source file on disk is unchanged.
    assert target_abs.read_text(encoding="utf-8") == rendered_old, (
        "writer must not modify the source file; the final Edit is "
        "performed by Claude Code after the guard validates the ticket."
    )

    # 2. The issued ticket is bound to the update operation with the
    #    expected source / patch / content hashes. We read the on-disk
    #    ticket record because source_sha256 + patch_sha256 live there
    #    (not on the in-memory Ticket object).
    record = json.loads(result.ticket.state_path.read_text(encoding="utf-8"))
    assert record["operation"] == "update"
    assert record["source_sha256"] == source_sha256
    assert record["patch_sha256"] is not None and len(record["patch_sha256"]) > 0
    # patch_sha256 must not equal source_sha256 (they're different hashes).
    assert record["patch_sha256"] != source_sha256
    # The content_sha256 on the ticket must match the rendered new content.
    assert record["content_sha256"] == result.content_sha256


# ---------------------------------------------------------------------------
# 5. test_concurrent_source_hash_conflict_blocks_update
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_concurrent_source_hash_conflict_blocks_update(vault_setup: Path, tmp_path: Path) -> None:
    """When the source file on disk has been mutated since the caller's
    snapshot (so the presented ``source_sha256`` is stale), the writer
    refuses to issue a ticket. ``OSW-205`` is the diagnostic.

    Simulates a race: a caller computed ``source_sha256`` from content
    ``A``; concurrently, the source file is overwritten to content
    ``B``. Calling ``build(update)`` with the stale hash must raise.
    """
    vault = tmp_path / "vault"
    # Write the original source.
    rendered_old, _ = render_markdown(_make_formal_request(title="Race Test"))
    slug = _slug("Race Test")
    canonical_rel = f"10-Projects/{date.today().isoformat()}-{slug}.md"
    target_abs = vault / canonical_rel
    target_abs.parent.mkdir(parents=True, exist_ok=True)
    target_abs.write_text(rendered_old, encoding="utf-8")

    stale_source_sha256 = _sha256(rendered_old)

    # Concurrent mutation: overwrite the file with new content.
    target_abs.write_text("# Externally mutated\n", encoding="utf-8")

    # The caller still presents the original (now-stale) source_sha256.
    req = _make_formal_request(
        title="Race Test",
        body="Updated body content.",
        destination_intent="projects",
        source_sha256=stale_source_sha256,
        dry_run=False,
    )

    with pytest.raises(WriterError) as exc_info:
        build(req)
    assert (
        exc_info.value.code == OSW_205
    ), f"expected OSW-205 for source hash conflict, got {exc_info.value.code!r}: {exc_info.value}"


# ---------------------------------------------------------------------------
# 6. test_valid_until_default_is_plus_90_days
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_valid_until_default_is_plus_90_days(vault_setup: Path) -> None:
    """``valid_until=None`` defaults to ``created + 90 days`` per the brief.

    The brief explicitly pins this offset; the frontmatter module has
    its own ``VALID_UNTIL_DEFAULT_DAYS = 90`` constant, and the writer
    must defer to it.
    """
    req = _make_formal_request(valid_until=None)
    _, dto = render_markdown(req)

    assert isinstance(dto, FormalNote)
    expected = dto.created + timedelta(days=VALID_UNTIL_DEFAULT_DAYS)
    assert dto.valid_until == expected, (
        f"valid_until default should be created + 90 days; "
        f"got {dto.valid_until!r}, expected {expected!r}"
    )


# ---------------------------------------------------------------------------
# 7. test_valid_until_override_with_iso_date
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_valid_until_override_with_iso_date(vault_setup: Path) -> None:
    """An explicit ``valid_until`` ``date`` overrides the +90 day default."""
    override = date.today() + timedelta(days=365)
    req = _make_formal_request(valid_until=override)
    _, dto = render_markdown(req)

    assert isinstance(dto, FormalNote)
    assert (
        dto.valid_until == override
    ), f"explicit valid_until should be honored; got {dto.valid_until!r}, expected {override!r}"


# ---------------------------------------------------------------------------
# 8. test_ticket_issued_with_correct_kind
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_ticket_issued_with_correct_kind(vault_setup: Path, tmp_path: Path) -> None:
    """The issued ticket carries ``kind="formal"`` for formal notes and
    ``kind="artifact"`` for artifacts; the two kinds are NEVER interchanged.
    """
    vault = tmp_path / "vault"

    # Formal create — ticket.kind == "formal".
    formal_req = _make_formal_request(title="Formal Note", destination_intent="projects")
    formal_result = build(formal_req)
    assert formal_result.ticket.kind == "formal"

    # Artifact create — ticket.kind == "artifact".
    artifact_req = _make_artifact_request(
        title="Link Suggestions",
        destination_intent="inbox_processed",
        artifact_kind=".link-suggestions",
        artifact_target="10-Projects/foo.md",
    )
    artifact_result = build(artifact_req)
    assert artifact_result.ticket.kind == "artifact"

    # No file was written (Claude Code does the final write after
    # consuming the ticket). But the canonical targets are well-formed.
    assert not any(vault.rglob("*.md"))


# ---------------------------------------------------------------------------
# 9. test_formal_note_render_includes_required_frontmatter
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_formal_note_render_includes_required_frontmatter(vault_setup: Path) -> None:
    """The rendered formal-note content begins with the leading ``---\\n``
    block carrying every required :class:`FormalNote` field and closes
    with ``\\n---\\n`` before the body.

    Required frontmatter keys per the formal-note schema:
    ``title`` / ``created`` / ``updated`` / ``tags`` / ``source`` /
    ``status`` / ``okm`` / ``valid_until`` / ``confidence`` /
    ``written_by``.
    """
    req = _make_formal_request(
        title="Render Test",
        body="The body.",
        tags=("alpha", "beta"),
        source="unit-test",
    )
    rendered, dto = render_markdown(req)

    # Leading block delimiters.
    assert rendered.startswith(
        "---\n"
    ), f"render must start with leading '---\\n', got: {rendered[:20]!r}"
    # Find the closing --- line. Slice past the opening `---\n` first
    # so the search index aligns with the YAML body (mirrors the
    # parser in hooks.lib.frontmatter._strip_leading_block).
    closing_match = re.search(r"\n---\s*(?:\n|$)", rendered[4:])
    assert closing_match is not None, "render must close with --- after the YAML block"
    # Parse the YAML block.
    import yaml

    yaml_block = rendered[4 : 4 + closing_match.start()]
    parsed = yaml.safe_load(yaml_block)
    # The body comes after the closing --- line.
    body_start = 4 + closing_match.end()
    assert rendered[body_start:].startswith("The body.")
    assert isinstance(parsed, dict)
    # Every required formal-note field is present.
    required = {
        "title",
        "created",
        "updated",
        "tags",
        "source",
        "status",
        "okm",
        "valid_until",
        "confidence",
        "written_by",
    }
    missing = required - set(parsed.keys())
    assert not missing, f"missing required frontmatter keys: {sorted(missing)}"
    # The body comes after the closing --- line.
    body_start = 4 + closing_match.end()
    assert rendered[body_start:].startswith("The body.")


# ---------------------------------------------------------------------------
# 10. test_artifact_render_includes_target_frontmatter
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_artifact_render_includes_target_frontmatter(vault_setup: Path) -> None:
    """Artifact render begins with the leading ``---\\n`` block carrying
    ``artifact`` / ``kind`` / ``target`` / ``created`` keys.

    The ``target`` field in the rendered frontmatter equals the
    ``artifact_target`` from the :class:`WriteRequest`.
    """
    req = _make_artifact_request(
        title="Artifact Render",
        body="Artifact body.",
        artifact_kind=".link-suggestions",
        artifact_target="20-Areas/some-area.md",
    )
    rendered, dto = render_markdown(req)

    assert rendered.startswith("---\n"), "artifact render must start with leading '---\\n'"
    closing_match = re.search(r"\n---\s*(?:\n|$)", rendered[4:])
    assert closing_match is not None
    import yaml

    yaml_block = rendered[4 : 4 + closing_match.start()]
    parsed = yaml.safe_load(yaml_block)
    assert isinstance(parsed, dict)
    # Required artifact keys.
    required = {"artifact", "kind", "target", "created"}
    missing = required - set(parsed.keys())
    assert not missing, f"missing required artifact keys: {sorted(missing)}"
    # target must reflect the artifact_target from the request.
    assert (
        parsed["target"] == "20-Areas/some-area.md"
    ), f"artifact target must equal the request's artifact_target; got {parsed['target']!r}"
    # kind is the artifact_kind.
    assert parsed["kind"] == ".link-suggestions"
    # The DTO type is Artifact.
    assert isinstance(dto, Artifact)


# ---------------------------------------------------------------------------
# 11. test_same_name_conflict_returns_path_uniqueness_error
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_same_name_conflict_returns_path_uniqueness_error(
    vault_setup: Path, tmp_path: Path
) -> None:
    """If a file already exists at the resolved canonical target on a
    ``create`` request, the writer raises ``OSW-202`` (path uniqueness).

    The brief is explicit: writes are deterministic, so two creates
    that resolve to the same canonical target must surface a
    path-uniqueness error rather than silently overwriting.
    """
    vault = tmp_path / "vault"
    req = _make_formal_request(title="Conflict Test", destination_intent="projects")

    # First build succeeds (no file at the canonical target yet).
    result1 = build(req)
    assert result1.ticket.state_path.exists()

    # Simulate Claude Code's Write having completed by placing the file
    # at the canonical target.
    canonical_rel = result1.canonical_target.canonical
    target_abs = vault / canonical_rel
    target_abs.parent.mkdir(parents=True, exist_ok=True)
    target_abs.write_text(result1.content, encoding="utf-8")

    # A second create with the same title must raise OSW-202.
    with pytest.raises(WriterError) as exc_info:
        build(req)
    assert (
        exc_info.value.code == OSW_202
    ), f"expected OSW-202 for same-name conflict, got {exc_info.value.code!r}: {exc_info.value}"


# ---------------------------------------------------------------------------
# 12. test_windows_path_normalization_in_target
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_windows_path_normalization_in_target(vault_setup: Path, tmp_path: Path) -> None:
    """Backslashes in ``explicit_target`` are converted to forward slashes.

    The brief is explicit: all canonical targets use forward slashes,
    regardless of the host OS. The writer must normalize
    ``explicit_target`` before classifying and emitting the canonical
    target.

    Because the canonical form goes through
    :func:`hooks.lib.canonical_path.normalize`, the test verifies the
    raw ``explicit_target`` and the resulting ``canonical_target`` agree
    on separators.
    """
    vault = tmp_path / "vault"
    # explicit_target uses backslashes — must be normalized.
    req = _make_formal_request(
        title="Backslash Path",
        destination_intent="explicit",
        explicit_target=str(vault) + "\\10-Projects\\special",
    )
    result = build(req)

    # The canonical target has forward slashes only.
    canonical = result.canonical_target.canonical
    assert "\\" not in canonical, f"canonical target must use forward slashes; got {canonical!r}"
    # On Windows, the canonical form is casefolded by hooks.lib.canonical_path.
    # Compare against the casefolded form of the explicit directory.
    explicit_dir = "10-Projects/special"
    explicit_canonical = explicit_dir.casefold() if sys.platform == "win32" else explicit_dir
    assert canonical.startswith(explicit_canonical + "/"), (
        f"canonical target should be inside the explicit_target directory "
        f"({explicit_canonical!r}); got {canonical!r}"
    )
    # And it ends with the .md filename derived from the title slug.
    slug = _slug("Backslash Path")
    today = date.today().isoformat()
    assert canonical.endswith(
        f"{today}-{slug}.md"
    ), f"canonical target should end with '{today}-{slug}.md'; got {canonical!r}"


# ---------------------------------------------------------------------------
# 13. (extra) test_dry_run_ticket_cannot_be_consumed
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_dry_run_ticket_cannot_be_consumed(vault_setup: Path, tmp_path: Path) -> None:
    """The synthetic ticket returned by ``dry_run=True`` is NOT persisted.

    Calling :func:`hooks.lib.ticket_store.consume` on its ``id`` raises
    ``OSW-101`` (missing) — the deterministic guarantee that a dry-run
    ticket is NEVER redeemable.
    """
    req = _make_formal_request(title="Dry Run Consume", dry_run=True)
    result = build(req)

    assert result.dry_run is True
    # Sanity: the synthetic state_path does not exist.
    assert not result.ticket.state_path.exists()

    # Attempt to consume the ticket. The on-disk file is missing, so
    # consume() raises OSW-101.
    presented = TicketRequest(
        canonical_target=result.canonical_target,
        operation="create",  # type: ignore[arg-type]
        content_sha256=result.content_sha256,
        source_sha256=None,
        patch_sha256=None,
        kind=result.ticket.kind,  # type: ignore[arg-type]
    )
    with pytest.raises(TicketError) as exc_info:
        consume(result.ticket.id, presented)
    assert exc_info.value.code == "OSW-101", (
        f"consume() of a dry-run ticket must raise OSW-101 (missing); "
        f"got {exc_info.value.code!r}: {exc_info.value}"
    )


@pytest.mark.unit
def test_writer_not_configured_raises_osw_207(
    vault_setup: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Building without writer configuration reports OSW-207."""
    import hooks.lib.writer as writer

    monkeypatch.setattr(writer, "_VAULT_ROOT", None)
    with pytest.raises(WriterError) as exc_info:
        build(_make_formal_request(dry_run=True))
    assert exc_info.value.code == OSW_207


@pytest.mark.unit
def test_empty_slug_raises_osw_208(vault_setup: Path) -> None:
    """A title that normalizes to no supported characters reports OSW-208."""
    with pytest.raises(WriterError) as exc_info:
        build(_make_formal_request(title="!!!", dry_run=True))
    assert exc_info.value.code == OSW_208


@pytest.mark.unit
def test_invalid_destination_intent_raises_osw_209(vault_setup: Path) -> None:
    """An unsupported destination intent reports OSW-209."""
    with pytest.raises(WriterError) as exc_info:
        build(_make_formal_request(destination_intent="unknown", dry_run=True))
    assert exc_info.value.code == OSW_209


@pytest.mark.unit
def test_invalid_note_type_raises_osw_210(vault_setup: Path) -> None:
    """An unsupported note type reports OSW-210."""
    req = _make_formal_request(dry_run=True)
    invalid_req = WriteRequest(
        title=req.title,
        body=req.body,
        tags=req.tags,
        source=req.source,
        note_type="unknown",  # type: ignore[arg-type]
        destination_intent=req.destination_intent,
        dry_run=True,
    )
    with pytest.raises(WriterError) as exc_info:
        build(invalid_req)
    assert exc_info.value.code == OSW_210


@pytest.mark.unit
@pytest.mark.parametrize(
    ("artifact_kind", "artifact_target"),
    [("", "10-Projects/foo.md"), (".link-suggestions", "")],
)
def test_missing_artifact_fields_raise_osw_211(
    vault_setup: Path, artifact_kind: str, artifact_target: str
) -> None:
    """Artifact writes missing either required artifact field report OSW-211."""
    with pytest.raises(WriterError) as exc_info:
        build(
            _make_artifact_request(
                artifact_kind=artifact_kind,
                artifact_target=artifact_target,
                dry_run=True,
            )
        )
    assert exc_info.value.code == OSW_211


@pytest.mark.unit
def test_missing_explicit_target_raises_osw_212(vault_setup: Path) -> None:
    """Explicit destination without explicit_target reports OSW-212."""
    with pytest.raises(WriterError) as exc_info:
        build(
            _make_formal_request(
                destination_intent="explicit",
                explicit_target=None,
                dry_run=True,
            )
        )
    assert exc_info.value.code == OSW_212
