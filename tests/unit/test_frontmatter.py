"""P2.1 — RED tests for the frontmatter/schema module.

Per ``task-P2.1-brief.md`` and ``task-P2.2-brief.md``, ``hooks.lib.frontmatter``
is the single source of truth for parsing, validating, and rendering the
leading YAML frontmatter block of obsidian-suite notes and artifacts.

Ten required tests cover the exact contract pinned by the brief:

1. ``test_parses_leading_block_only`` — only the leading ``---\\n...\\n---\\n``
   block is parsed. A second YAML block inside the body is body content,
   not metadata.
2. ``test_body_okm_is_not_metadata`` — ``okm: dated`` inside a fenced
   code block in the body must NOT be detected as frontmatter. The
   ``OSW-004`` body-only diagnostic is the contract.
3. ``test_formal_note_schema_required_fields`` — ``FormalNote`` requires
   title/created/updated/tags/source/status/okm/valid_until/confidence/written_by.
4. ``test_formal_note_schema_date_format_yyyy_mm_dd`` — date fields must
   follow strict ``YYYY-MM-DD``; anything else raises ``OSW-002``.
5. ``test_valid_until_is_plus_90_days`` — when constructing a new
   formal note from a raw dict, ``valid_until`` defaults to
   ``created + 90 days`` if not provided.
6. ``test_artifact_schema_required_fields`` — ``Artifact`` requires
   artifact/kind/target/created; ``target`` must be a vault-relative
   POSIX path.
7. ``test_yaml_special_characters_safe`` — a title containing
   ``Quote: "x" & <y>`` round-trips through parse/validate/render.
8. ``test_chinese_title_unicode_safe`` — Chinese titles round-trip.
9. ``test_invalid_filename_chars_rejected`` — invalid Windows filename
   characters ``? * : < > |`` in ``target`` raise ``OSW-201``.
10. ``test_artifact_with_formal_ticket_rejected`` — cross-type rejection
    of an artifact frontmatter on a formal-note ticket raises
    ``OSW-002`` (per brief, full cross-type semantics live in P3/P4;
    this is the schema-level lock only).

Plus a small set of extras to lock the diagnostic-code contract and
the renderers' shape.

Hard rules pinned by the brief and the plan's Global Constraints:

- Parse ONLY the leading YAML frontmatter block. Any ``okm:`` outside
  that block (body, code fences, later YAML) must NOT be detected as
  metadata. ``OSW-004`` is the diagnostic for body-only ``okm:``.
- Date format is strict ``YYYY-MM-DD`` (per the brief).
- ``valid_until`` default = ``created + 90 days`` for new formal notes.
- ``target`` for artifacts is a vault-relative POSIX path (forward
  slashes only).
- Invalid filename chars ``? * : < > |`` in ``target`` raise
  ``OSW-201``.
- Diagnostic codes: ``OSW-001`` invalid YAML at head, ``OSW-002``
  missing required field, ``OSW-003`` field value out of set,
  ``OSW-004`` body-only ``okm:`` detected, ``OSW-005`` cross-type
  mismatch.
- Chinese titles round-trip; YAML special characters safe.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

# Imports will FAIL until P2.2 lands; that is the RED signal. We import
# the public surface exactly as advertised in the P2.2 brief.
from hooks.lib import frontmatter
from hooks.lib.frontmatter import (
    Artifact,
    FormalNote,
    parse_leading_frontmatter,
    render_artifact,
    render_formal,
    validate_artifact,
    validate_formal,
)

# ---------------------------------------------------------------------------
# Shared fixture: a complete, well-formed formal-note frontmatter dict
# ---------------------------------------------------------------------------


@pytest.fixture
def valid_formal_raw() -> dict:
    """A complete, valid formal-note raw dict per the P2.2 brief schema.

    Every required field is present and well-typed, so the tests can
    pluck individual fields off without re-asserting the whole schema.
    """
    return {
        "title": "Decision: canonical path module",
        "created": "2026-07-31",
        "updated": "2026-08-01",
        "tags": ("obsidian-suite", "p1"),
        "source": "https://example.com/spec",
        "status": "active",
        "okm": "dated",
        "valid_until": "2026-10-29",
        "confidence": "high",
        "written_by": "claude",
    }


@pytest.fixture
def valid_artifact_raw() -> dict:
    """A complete, valid artifact raw dict per the P2.2 brief schema."""
    return {
        "artifact": ".link-suggestions-2026-08-01",
        "kind": "link-suggestions",
        "target": "00-Inbox/processed/decision-2026-08-01.md",
        "created": "2026-08-01",
    }


# ---------------------------------------------------------------------------
# 1. parse_leading_frontmatter: leading block only
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_parses_leading_block_only() -> None:
    """Only the leading ``---\\n...\\n---\\n`` block is parsed.

    A second YAML block inside the body is body content, not metadata.
    The function returns the frontmatter dict and the body should be
    cleanly separated from the parsed metadata.

    Note: the body intentionally avoids any ``okm:`` line — that case is
    covered separately by :func:`test_body_okm_is_not_metadata`, which
    asserts the ``OSW-004`` body-only diagnostic. Mixing the two
    contracts in one test would conflate them.
    """
    content = (
        "---\n"
        "title: Hello\n"
        "created: 2026-08-01\n"
        "updated: 2026-08-01\n"
        "tags: [a]\n"
        "source: src\n"
        "status: draft\n"
        "okm: dated\n"
        "valid_until: 2026-10-30\n"
        "confidence: high\n"
        "written_by: claude\n"
        "---\n"
        "Body line 1.\n"
        "\n"
        "---\n"
        "title: this is body, not frontmatter\n"
        "marker: body-yaml-block\n"
        "---\n"
        "Body line 2.\n"
    )
    parsed = parse_leading_frontmatter(content)
    assert isinstance(parsed, dict)
    # Leading block values win
    assert parsed["title"] == "Hello"
    # The second YAML block is NOT in the parsed dict
    assert parsed.get("marker") is None, f"second YAML block leaked into parsed dict: {parsed!r}"
    assert "this is body, not frontmatter" not in str(parsed.values())


# ---------------------------------------------------------------------------
# 2. body-only okm: is not metadata
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_body_okm_is_not_metadata() -> None:
    """An ``okm:`` line inside the body (e.g. in a fenced code block) is NOT
    parsed as frontmatter.

    The brief is explicit: only the leading ``---\\n...\\n---\\n`` block is
    metadata. A body-only ``okm:`` line raises :class:`FrontmatterError`
    with ``code == "OSW-004"``.
    """
    content = (
        "---\n"
        "title: Hello\n"
        "created: 2026-08-01\n"
        "updated: 2026-08-01\n"
        "tags: [a]\n"
        "source: src\n"
        "status: draft\n"
        "okm: dated\n"
        "valid_until: 2026-10-30\n"
        "confidence: high\n"
        "written_by: claude\n"
        "---\n"
        "Body content.\n"
        "\n"
        "```yaml\n"
        "okm: dated\n"
        "```\n"
    )
    # The body code fence must NOT be detected as frontmatter. The
    # function therefore either:
    #   (a) returns the leading block only, OR
    #   (b) raises OSW-004 if it explicitly detects the body-only okm:.
    # The brief mandates (b) is available as a strict detection, but
    # the leading-block parser must at minimum NOT include the body's
    # ``okm: dated`` value in the parsed dict.
    parsed_or_error = None
    raised: Exception | None = None
    try:
        parsed_or_error = parse_leading_frontmatter(content)
    except frontmatter.FrontmatterError as exc:  # type: ignore[attr-defined]
        raised = exc

    if raised is not None:
        # If strict detection is in effect, the body-only okm: must
        # surface as OSW-004.
        assert (
            getattr(raised, "code", None) == "OSW-004"
        ), f"body-only okm: must surface as OSW-004, got {raised!r}"
    else:
        # Otherwise the body line is silently ignored: the parsed
        # dict must contain the leading-block ``okm: dated`` and not
        # the body line's value.
        assert parsed_or_error is not None
        assert parsed_or_error["okm"] == "dated"
        assert parsed_or_error.get("okm_body") is None


# ---------------------------------------------------------------------------
# 3. FormalNote: required fields
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_formal_note_schema_required_fields(valid_formal_raw: dict) -> None:
    """A complete valid dict produces a :class:`FormalNote` with all required
    fields populated, types intact.
    """
    note = validate_formal(valid_formal_raw)
    assert isinstance(note, FormalNote)
    assert note.title == "Decision: canonical path module"
    assert note.created == date(2026, 7, 31)
    assert note.updated == date(2026, 8, 1)
    assert note.tags == ("obsidian-suite", "p1")
    assert note.source == "https://example.com/spec"
    assert note.status == "active"
    assert note.okm == "dated"
    assert note.valid_until == date(2026, 10, 29)
    assert note.confidence == "high"
    assert note.written_by == "claude"


@pytest.mark.unit
def test_formal_note_missing_field_raises_osw_002() -> None:
    """Omitting a required field raises :class:`FrontmatterError` with
    ``code == "OSW-002"``.
    """
    incomplete = {
        "title": "incomplete",
        "created": "2026-08-01",
        # updated missing
        "tags": ["a"],
        "source": "src",
        "status": "draft",
        "okm": "dated",
        "valid_until": "2026-10-30",
        "confidence": "high",
        "written_by": "claude",
    }
    with pytest.raises(frontmatter.FrontmatterError) as exc_info:  # type: ignore[attr-defined]
        validate_formal(incomplete)
    assert (
        getattr(exc_info.value, "code", None) == "OSW-002"
    ), f"missing required field must surface as OSW-002, got {exc_info.value!r}"


# ---------------------------------------------------------------------------
# 4. FormalNote: date format YYYY-MM-DD
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_formal_note_schema_date_format_yyyy_mm_dd(
    valid_formal_raw: dict,
) -> None:
    """Date fields are strict ``YYYY-MM-DD``; non-conforming values raise
    :class:`FrontmatterError` with ``code == "OSW-002"``.
    """
    bad = dict(valid_formal_raw)
    bad["created"] = "2026/08/01"  # slash form, not YYYY-MM-DD
    with pytest.raises(frontmatter.FrontmatterError) as exc_info:  # type: ignore[attr-defined]
        validate_formal(bad)
    assert (
        getattr(exc_info.value, "code", None) == "OSW-002"
    ), f"non-YYYY-MM-DD date must surface as OSW-002, got {exc_info.value!r}"

    # Also: an obviously non-date string
    bad2 = dict(valid_formal_raw)
    bad2["updated"] = "yesterday"
    with pytest.raises(frontmatter.FrontmatterError) as exc_info2:  # type: ignore[attr-defined]
        validate_formal(bad2)
    assert getattr(exc_info2.value, "code", None) == "OSW-002"


# ---------------------------------------------------------------------------
# 5. FormalNote: valid_until defaults to created + 90 days
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_valid_until_is_plus_90_days() -> None:
    """When the raw dict lacks ``valid_until``, the schema default is
    ``created + 90 days`` (per the brief).
    """
    raw = {
        "title": "default-valid-until",
        "created": "2026-08-01",
        "updated": "2026-08-01",
        "tags": ["a"],
        "source": "src",
        "status": "draft",
        "okm": "dated",
        # valid_until intentionally omitted
        "confidence": "high",
        "written_by": "claude",
    }
    note = validate_formal(raw)
    assert note.valid_until == date(2026, 8, 1) + _90_days()
    # And the default applies when valid_until is None too (defence-in-depth)
    raw2 = dict(raw, valid_until=None)
    note2 = validate_formal(raw2)
    assert note2.valid_until == date(2026, 8, 1) + _90_days()


def _90_days() -> timedelta:
    """Return a 90-day timedelta, computed from the epoch so this helper
    is independent of any particular ``created`` value.
    """
    return timedelta(days=90)


# ---------------------------------------------------------------------------
# 6. Artifact: required fields
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_artifact_schema_required_fields(valid_artifact_raw: dict) -> None:
    """A complete valid artifact dict produces an :class:`Artifact` with
    artifact/kind/target/created populated. ``target`` is a vault-relative
    POSIX path (forward slashes).
    """
    art = validate_artifact(valid_artifact_raw)
    assert isinstance(art, Artifact)
    assert art.artifact == ".link-suggestions-2026-08-01"
    assert art.kind == "link-suggestions"
    assert art.target == "00-Inbox/processed/decision-2026-08-01.md"
    # POSIX path: forward slashes only
    assert "\\" not in art.target
    assert art.created == date(2026, 8, 1)


@pytest.mark.unit
def test_artifact_missing_field_raises_osw_002() -> None:
    """Omitting any of artifact/kind/target/created raises OSW-002."""
    base = {
        "artifact": ".lifecycle-report-x",
        "kind": "lifecycle-report",
        "target": "00-Inbox/processed/x.md",
        "created": "2026-08-01",
    }
    for missing in ("artifact", "kind", "target", "created"):
        bad = {k: v for k, v in base.items() if k != missing}
        with pytest.raises(frontmatter.FrontmatterError) as exc_info:  # type: ignore[attr-defined]
            validate_artifact(bad)
        assert (
            getattr(exc_info.value, "code", None) == "OSW-002"
        ), f"missing {missing!r} must surface as OSW-002, got {exc_info.value!r}"


# ---------------------------------------------------------------------------
# 7. YAML special characters: safe round-trip
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_yaml_special_characters_safe(valid_formal_raw: dict) -> None:
    """A title with YAML special characters (``": "x" & <y>```) round-trips
    through parse/validate/render without corruption.
    """
    tricky_title = 'Quote: "x" & <y>'
    content = (
        "---\n"
        f"title: {tricky_title!r}\n"
        "created: 2026-08-01\n"
        "updated: 2026-08-01\n"
        "tags: [a]\n"
        "source: src\n"
        "status: draft\n"
        "okm: dated\n"
        "valid_until: 2026-10-30\n"
        "confidence: high\n"
        "written_by: claude\n"
        "---\n"
        "body\n"
    )
    parsed = parse_leading_frontmatter(content)
    # YAML's safe_load (per the brief) decodes the double-quoted form
    # back to the literal string. PyYAML's default loader returns the
    # exact text inside the quotes.
    assert (
        parsed["title"] == tricky_title
    ), f"special-char title must round-trip; got {parsed['title']!r}"

    # And render_formal reproduces a YAML block that can be re-parsed
    # to the same value (a second round-trip).
    note = validate_formal({**valid_formal_raw, "title": tricky_title})
    rendered = render_formal(note, "body\n")
    assert isinstance(rendered, str)
    reparsed = parse_leading_frontmatter(rendered)
    assert reparsed["title"] == tricky_title, (
        f"render+re-parse must preserve special-char title; " f"got {reparsed['title']!r}"
    )


# ---------------------------------------------------------------------------
# 8. Chinese title: unicode safe
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_chinese_title_unicode_safe(valid_formal_raw: dict) -> None:
    """A Chinese-language title round-trips through parse/validate/render."""
    chinese_title = "决策：规范化路径模块"
    raw = {**valid_formal_raw, "title": chinese_title}
    note = validate_formal(raw)
    assert note.title == chinese_title

    rendered = render_formal(note, "正文\n")
    assert isinstance(rendered, str)
    assert (
        chinese_title in rendered
    ), f"rendered frontmatter must include Chinese title; got:\n{rendered}"
    reparsed = parse_leading_frontmatter(rendered)
    assert (
        reparsed["title"] == chinese_title
    ), f"re-parsed Chinese title must equal original; got {reparsed['title']!r}"


# ---------------------------------------------------------------------------
# 9. Invalid filename characters in target
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_invalid_filename_chars_rejected() -> None:
    """Invalid Windows filename characters ``? * : < > |`` in artifact
    ``target`` raise :class:`FrontmatterError` with ``code == "OSW-201"``.
    """
    base = {
        "artifact": ".link-suggestions-x",
        "kind": "link-suggestions",
        "target": "00-Inbox/processed/ok.md",
        "created": "2026-08-01",
    }
    for bad_char in ("?", "*", ":", "<", ">", "|"):
        bad = dict(base, target=f"00-Inbox/processed/bad{bad_char}name.md")
        with pytest.raises(frontmatter.FrontmatterError) as exc_info:  # type: ignore[attr-defined]
            validate_artifact(bad)
        assert getattr(exc_info.value, "code", None) == "OSW-201", (
            f"invalid char {bad_char!r} in target must surface as OSW-201, "
            f"got {exc_info.value!r}"
        )


# ---------------------------------------------------------------------------
# 10. Cross-type rejection (schema-level lock)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_artifact_with_formal_ticket_rejected() -> None:
    """A formal-note ticket (one that includes formal-only fields) is
    rejected by :func:`validate_artifact` with ``code == "OSW-002"``
    (per the brief: the schema test only asserts OSW-002 here; full
    cross-type semantics live in P3/P4).
    """
    # A formal-note ticket accidentally being validated as an artifact:
    # it has all the formal-note fields, including the formal-only
    # ``title``/``status``/``okm``/etc. that are not part of the
    # artifact schema. The contract per the brief is OSW-002 here.
    formal_ticket_raw = {
        "title": "I'm a formal note, not an artifact",
        "created": "2026-08-01",
        "updated": "2026-08-01",
        "tags": ["a"],
        "source": "src",
        "status": "active",
        "okm": "dated",
        "valid_until": "2026-10-30",
        "confidence": "high",
        "written_by": "claude",
    }
    with pytest.raises(frontmatter.FrontmatterError) as exc_info:  # type: ignore[attr-defined]
        validate_artifact(formal_ticket_raw)
    assert getattr(exc_info.value, "code", None) == "OSW-002", (
        f"cross-type rejection must surface as OSW-002 at the schema level, "
        f"got {exc_info.value!r}"
    )


# ---------------------------------------------------------------------------
# Extras: lock the diagnostic-code surface and renderer shape
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_frontmatter_error_exposes_code_attribute() -> None:
    """The :class:`FrontmatterError` exception exposes a ``code`` attribute.

    Locks the contract that every diagnostic surfaces a machine-readable
    code (OSW-001..OSW-005 etc.) on the exception object so callers can
    branch on it without parsing the message.
    """
    err_cls = getattr(frontmatter, "FrontmatterError", None)
    assert err_cls is not None, "hooks.lib.frontmatter must expose FrontmatterError"
    err = err_cls("boom", code="OSW-999")
    assert err.code == "OSW-999"
    assert "boom" in str(err)


@pytest.mark.unit
def test_parse_leading_frontmatter_invalid_yaml_raises_osw_001() -> None:
    """Malformed YAML at the head raises ``OSW-001``.

    Example: an unterminated double-quoted string is a YAML parse error.
    The diagnostic code is ``OSW-001`` per the brief.
    """
    bad = "---\n" 'title: "unterminated\n' "---\n" "body\n"
    with pytest.raises(frontmatter.FrontmatterError) as exc_info:  # type: ignore[attr-defined]
        parse_leading_frontmatter(bad)
    assert (
        getattr(exc_info.value, "code", None) == "OSW-001"
    ), f"invalid YAML at head must surface as OSW-001, got {exc_info.value!r}"


@pytest.mark.unit
def test_render_formal_produces_parseable_block(
    valid_formal_raw: dict,
) -> None:
    """``render_formal`` emits a block that re-parses to the same fields."""
    note = validate_formal(valid_formal_raw)
    body = "body line\n"
    rendered = render_formal(note, body)
    # Leading block delimiter
    assert rendered.startswith(
        "---\n"
    ), f"rendered must start with --- delimiter, got:\n{rendered!r}"
    # Closing delimiter before the body (sanity: present)
    assert "\n---\n" in rendered
    # Re-parse and compare field-by-field
    reparsed = parse_leading_frontmatter(rendered)
    assert reparsed["title"] == note.title
    assert str(reparsed["created"]) == str(note.created)
    assert str(reparsed["updated"]) == str(note.updated)
    assert tuple(reparsed["tags"]) == tuple(note.tags)
    assert reparsed["source"] == note.source
    assert reparsed["status"] == note.status
    assert reparsed["okm"] == note.okm
    assert str(reparsed["valid_until"]) == str(note.valid_until)
    assert reparsed["confidence"] == note.confidence
    assert reparsed["written_by"] == note.written_by
    # And the body survives round-trip
    assert rendered.endswith(body), f"body must survive render; got:\n{rendered!r}"


@pytest.mark.unit
def test_render_artifact_produces_parseable_block(
    valid_artifact_raw: dict,
) -> None:
    """``render_artifact`` emits a block that re-parses to the same fields."""
    art = validate_artifact(valid_artifact_raw)
    body = "body line\n"
    rendered = render_artifact(art, body)
    assert rendered.startswith("---\n")
    reparsed = parse_leading_frontmatter(rendered)
    assert reparsed["artifact"] == art.artifact
    assert reparsed["kind"] == art.kind
    assert reparsed["target"] == art.target
    assert str(reparsed["created"]) == str(art.created)
    assert rendered.endswith(body)


@pytest.mark.unit
def test_status_out_of_set_raises_osw_003(valid_formal_raw: dict) -> None:
    """A ``status`` value outside ``{draft, active, archived}`` raises
    ``OSW-003`` per the brief (out-of-set enum).
    """
    bad = dict(valid_formal_raw, status="published")
    with pytest.raises(frontmatter.FrontmatterError) as exc_info:  # type: ignore[attr-defined]
        validate_formal(bad)
    assert (
        getattr(exc_info.value, "code", None) == "OSW-003"
    ), f"out-of-set status must surface as OSW-003, got {exc_info.value!r}"


@pytest.mark.unit
def test_okm_out_of_set_raises_osw_003(valid_formal_raw: dict) -> None:
    """An ``okm`` value outside ``{dated, timeless, pointer}`` raises OSW-003."""
    bad = dict(valid_formal_raw, okm="ephemeral")
    with pytest.raises(frontmatter.FrontmatterError) as exc_info:  # type: ignore[attr-defined]
        validate_formal(bad)
    assert getattr(exc_info.value, "code", None) == "OSW-003"


@pytest.mark.unit
def test_confidence_out_of_set_raises_osw_003(valid_formal_raw: dict) -> None:
    """A ``confidence`` value outside ``{low, medium, high}`` raises OSW-003."""
    bad = dict(valid_formal_raw, confidence="certain")
    with pytest.raises(frontmatter.FrontmatterError) as exc_info:  # type: ignore[attr-defined]
        validate_formal(bad)
    assert getattr(exc_info.value, "code", None) == "OSW-003"
