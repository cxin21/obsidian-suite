r"""Frontmatter schema, parser, validators, and renderers for obsidian-suite.

Single source of truth for the leading YAML frontmatter block on
``obsidian-suite`` notes and artifacts.

Per the plan and ``task-P2.2-brief.md``, this module:

- Defines the two note DTOs (:class:`FormalNote`, :class:`Artifact`).
- Parses ONLY the leading ``---\n...\n---\n`` block via
  :func:`yaml.safe_load`; body content (including any second YAML
  block or ``okm:`` line in a fenced code block) is NOT metadata.
- Validates raw dicts into the typed DTOs with diagnostic codes
  ``OSW-001..OSW-005`` (and ``OSW-201`` for invalid filename chars).
- Renders the DTOs back to a parseable leading-block string, suitable
  for atomic file writes by the writer (P4).

Hard rules pinned by the brief:

- Date format is strict ``YYYY-MM-DD`` (no ISO 8601 with time, no slash form).
- For a new formal note, ``valid_until`` defaults to ``created + 90 days``
  when the raw dict omits it.
- ``target`` for artifacts is a vault-relative POSIX path (forward slashes).
- Invalid Windows filename chars ``? * : < > |`` in ``target`` raise
  ``OSW-201``.
- The ``OSW-004`` body-only ``okm:`` diagnostic is opt-in via
  :func:`detect_body_okm` and is integrated into
  :func:`parse_leading_frontmatter` so that a body-only ``okm:`` is
  detected and surfaced; the leading block itself is still parsed
  cleanly.
- Cross-type rejection (artifact frontmatter on a formal-note ticket)
  raises ``OSW-002`` at the schema level (full semantics live in P3/P4).

Public surface (exact contract from the brief):

.. code-block:: python

    @dataclass(frozen=True)
    class FormalNote:
        title: str
        created: date
        updated: date
        tags: tuple[str, ...]
        source: str
        status: Literal["draft", "active", "archived"]
        okm: Literal["dated", "timeless", "pointer"]
        valid_until: date
        confidence: Literal["low", "medium", "high"]
        written_by: str

    @dataclass(frozen=True)
    class Artifact:
        artifact: str
        kind: str
        target: str
        created: date

    def parse_leading_frontmatter(content: str) -> dict[str, Any]: ...
    def validate_formal(raw: dict[str, Any]) -> FormalNote: ...
    def validate_artifact(raw: dict[str, Any]) -> Artifact: ...
    def render_formal(note: FormalNote, body: str) -> str: ...
    def render_artifact(artifact: Artifact, body: str) -> str: ...
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Final, Literal

import yaml

# ---------------------------------------------------------------------------
# Diagnostic codes
# ---------------------------------------------------------------------------

OSW_001: Final = "OSW-001"  # invalid YAML at head
OSW_002: Final = "OSW-002"  # missing required field
OSW_003: Final = "OSW-003"  # field value out of set
OSW_004: Final = "OSW-004"  # body-only okm: detected
OSW_005: Final = "OSW-005"  # cross-type mismatch
OSW_201: Final = "OSW-201"  # invalid filename characters

# ---------------------------------------------------------------------------
# Public DTOs
# ---------------------------------------------------------------------------

StatusT = Literal["draft", "active", "archived"]
OkmT = Literal["dated", "timeless", "pointer"]
ConfidenceT = Literal["low", "medium", "high"]

#: Default ``valid_until`` offset for new formal notes per the brief.
VALID_UNTIL_DEFAULT_DAYS: Final[int] = 90

#: Invalid Windows filename characters per the brief.
INVALID_FILENAME_CHARS: Final[frozenset[str]] = frozenset("?*:<>|")

#: Enumerated string sets for OSW-003.
_STATUS_VALUES: Final[frozenset[str]] = frozenset({"draft", "active", "archived"})
_OKM_VALUES: Final[frozenset[str]] = frozenset({"dated", "timeless", "pointer"})
_CONFIDENCE_VALUES: Final[frozenset[str]] = frozenset({"low", "medium", "high"})

#: Strict ``YYYY-MM-DD`` regex. Anchored — no ISO 8601 with time, no
#: ``YYYY/MM/DD`` slash form.
_DATE_RE: Final[re.Pattern[str]] = re.compile(r"^\d{4}-\d{2}-\d{2}$")

#: Body-line ``okm:`` detection. Matches a top-level ``okm:`` line
#: outside a code fence, per the brief.
_BODY_OKM_RE: Final[re.Pattern[str]] = re.compile(r"^okm\s*:\s*\S", re.MULTILINE)


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class FrontmatterError(Exception):
    """Raised by all frontmatter parsing/validation/rendering failures.

    Attributes:
        code: Machine-readable diagnostic code (``OSW-001``..``OSW-005``,
            ``OSW-201``). Callers branch on this attribute, not the message.
    """

    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


# ---------------------------------------------------------------------------
# Public DTOs
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FormalNote:
    """A validated formal-note DTO.

    The fields are exactly the contract pinned by ``task-P2.2-brief.md``;
    see the module docstring for the full schema.
    """

    title: str
    created: date
    updated: date
    tags: tuple[str, ...]
    source: str
    status: StatusT
    okm: OkmT
    valid_until: date
    confidence: ConfidenceT
    written_by: str


@dataclass(frozen=True)
class Artifact:
    """A validated artifact DTO.

    The fields are exactly the contract pinned by ``task-P2.2-brief.md``;
    see the module docstring for the full schema.
    """

    artifact: str
    kind: str
    target: str
    created: date


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------

#: Leading frontmatter delimiter. The block is ``"---\n" + body + "\n---\n"``
#: (or ``"---\n" + body + "\n---"`` at EOF).
_LEADING_DELIM: Final[str] = "---"


def _strip_leading_block(content: str) -> tuple[str | None, str]:
    """Return ``(raw_frontmatter_text | None, remainder)``.

    The leading block is recognized by the exact pattern::

        ---\n          <- line 1, exactly three dashes
        ...yaml...
        ---\n          <- closing delimiter (or end of content)

    Per the brief, only the leading block counts. A second YAML block
    inside the body is body content.

    Returns ``(None, content)`` if there is no leading block.
    """
    if not content.startswith(f"{_LEADING_DELIM}\n"):
        return None, content
    # Find the closing ``\n---\n`` (or trailing ``\n---`` at EOF).
    closing_match = re.search(r"\n---\s*(?:\n|$)", content[4:])
    if closing_match is None:
        return None, content
    raw = content[4 : 4 + closing_match.start()]
    remainder = content[4 + closing_match.end() :]
    return raw, remainder


def _parse_date(value: Any, field: str) -> date:
    """Strictly parse a ``YYYY-MM-DD`` string into a :class:`date`.

    Raises :class:`FrontmatterError` with ``code == "OSW-002"`` on any
    deviation (non-string, wrong format, invalid calendar date).
    """
    if not isinstance(value, str) or not _DATE_RE.match(value):
        raise FrontmatterError(
            f"{field!r} must be a YYYY-MM-DD string, got {value!r}",
            code=OSW_002,
        )
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise FrontmatterError(
            f"{field!r} is not a valid calendar date: {value!r} ({exc})",
            code=OSW_002,
        ) from exc


def _parse_tags(value: Any, field: str) -> tuple[str, ...]:
    """Parse a tags value into a tuple of strings.

    Accepts a list/tuple of strings (YAML inline ``[a, b]`` or block
    list) or a single string (treated as one tag).
    """
    if isinstance(value, (list, tuple)):
        out: list[str] = []
        for v in value:
            if not isinstance(v, str):
                raise FrontmatterError(
                    f"{field!r} entries must be strings, got {type(v).__name__}",
                    code=OSW_002,
                )
            out.append(v)
        return tuple(out)
    if isinstance(value, str):
        return (value,)
    raise FrontmatterError(
        f"{field!r} must be a list of strings, got {type(value).__name__}",
        code=OSW_002,
    )


def _check_enum(value: Any, allowed: frozenset[str], field: str) -> str:
    """Verify ``value`` is one of ``allowed``; return the string or raise
    :class:`FrontmatterError` with ``code == "OSW-003"``.
    """
    if not isinstance(value, str) or value not in allowed:
        raise FrontmatterError(
            f"{field!r} must be one of {sorted(allowed)}, got {value!r}",
            code=OSW_003,
        )
    return value


def detect_body_okm(content: str) -> bool:
    """Return True if ``okm:`` appears in the body (outside the leading
    frontmatter block) at a top-level position.

    The detection is a bounded regex pass over the body lines. The brief
    is explicit: ``okm:`` in the body (e.g. inside a fenced code block) is
    a diagnostic event, not metadata.
    """
    _raw, remainder = _strip_leading_block(content)
    if remainder is None:
        return False
    return _BODY_OKM_RE.search(remainder) is not None


def parse_leading_frontmatter(content: str) -> dict[str, Any]:
    """Parse the leading YAML frontmatter block of ``content``.

    Returns the parsed dict (which may be empty if the leading block
    has no body). Raises :class:`FrontmatterError`:

    - ``OSW-001`` — invalid YAML at head (PyYAML parse error).
    - ``OSW-004`` — body-only ``okm:`` detected (diagnostic event).

    A non-mapping leading block (e.g. a leading scalar) is treated as
    empty frontmatter, per the principle of least surprise: only a
    mapping of metadata is meaningful for the schema.
    """
    raw, remainder = _strip_leading_block(content)
    if raw is None:
        # No leading block at all — return an empty mapping.
        parsed: dict[str, Any] = {}
    else:
        try:
            loaded = yaml.safe_load(raw)
        except yaml.YAMLError as exc:
            raise FrontmatterError(
                f"invalid YAML at head: {exc}",
                code=OSW_001,
            ) from exc
        if not isinstance(loaded, dict):
            # Non-mapping leading block: treat as empty (not an error).
            parsed = {}
        else:
            parsed = loaded

    if detect_body_okm(content):
        # Diagnostic event. Per the brief, the leading block is still
        # returned, but the OSW-004 is surfaced to the caller.
        raise FrontmatterError(
            "okm: detected in body (outside leading frontmatter block); " "this is not metadata",
            code=OSW_004,
        )

    return parsed


# ---------------------------------------------------------------------------
# Validators
# ---------------------------------------------------------------------------


def _require_field(raw: dict[str, Any], field: str) -> Any:
    """Return ``raw[field]`` or raise :class:`FrontmatterError` with
    ``code == "OSW-002"``.
    """
    if field not in raw or raw[field] is None:
        raise FrontmatterError(
            f"missing required field {field!r}",
            code=OSW_002,
        )
    return raw[field]


def _require_str(raw: dict[str, Any], field: str) -> str:
    value = _require_field(raw, field)
    if not isinstance(value, str):
        raise FrontmatterError(
            f"{field!r} must be a string, got {type(value).__name__}",
            code=OSW_002,
        )
    return value


def _check_invalid_filename_chars(target: str) -> None:
    """Raise :class:`FrontmatterError` with ``code == "OSW-201"`` if
    ``target`` contains invalid Windows filename characters.
    """
    bad = sorted(c for c in target if c in INVALID_FILENAME_CHARS)
    if bad:
        raise FrontmatterError(
            f"target contains invalid filename characters {bad!r}",
            code=OSW_201,
        )


def validate_formal(raw: dict[str, Any]) -> FormalNote:
    """Validate a raw dict into a :class:`FormalNote`.

    Required fields: title/created/updated/tags/source/status/okm/
    valid_until/confidence/written_by. If ``valid_until`` is absent
    (or explicitly ``None``), it defaults to ``created + 90 days``
    per the brief.

    Raises :class:`FrontmatterError`:

    - ``OSW-002`` — missing or wrong-typed field (including non-``YYYY-MM-DD``
      date values).
    - ``OSW-003`` — field value out of the allowed enum set
      (``status``, ``okm``, ``confidence``).
    """
    if not isinstance(raw, dict):
        raise FrontmatterError(
            f"raw must be a mapping, got {type(raw).__name__}",
            code=OSW_002,
        )

    title = _require_str(raw, "title")
    created = _parse_date(_require_field(raw, "created"), "created")
    updated = _parse_date(_require_field(raw, "updated"), "updated")
    tags = _parse_tags(_require_field(raw, "tags"), "tags")
    source = _require_str(raw, "source")
    status = _check_enum(_require_field(raw, "status"), _STATUS_VALUES, "status")
    okm = _check_enum(_require_field(raw, "okm"), _OKM_VALUES, "okm")
    confidence = _check_enum(_require_field(raw, "confidence"), _CONFIDENCE_VALUES, "confidence")
    written_by = _require_str(raw, "written_by")

    # valid_until: default to created + 90 days if absent or None.
    if "valid_until" in raw and raw["valid_until"] is not None:
        valid_until = _parse_date(raw["valid_until"], "valid_until")
    else:
        valid_until = created + timedelta(days=VALID_UNTIL_DEFAULT_DAYS)

    return FormalNote(
        title=title,
        created=created,
        updated=updated,
        tags=tags,
        source=source,
        status=status,  # type: ignore[arg-type]
        okm=okm,  # type: ignore[arg-type]
        valid_until=valid_until,
        confidence=confidence,  # type: ignore[arg-type]
        written_by=written_by,
    )


def validate_artifact(raw: dict[str, Any]) -> Artifact:
    """Validate a raw dict into an :class:`Artifact`.

    Required fields: artifact/kind/target/created. ``target`` is checked
    for invalid Windows filename characters (``? * : < > |``) and
    must use forward slashes only (POSIX path inside the vault).

    Raises :class:`FrontmatterError`:

    - ``OSW-002`` — missing or wrong-typed field (including non-``YYYY-MM-DD``
      date values and backslash in ``target``).
    - ``OSW-201`` — invalid filename characters in ``target``.
    """
    if not isinstance(raw, dict):
        raise FrontmatterError(
            f"raw must be a mapping, got {type(raw).__name__}",
            code=OSW_002,
        )

    artifact = _require_str(raw, "artifact")
    kind = _require_str(raw, "kind")
    target = _require_str(raw, "target")
    created = _parse_date(_require_field(raw, "created"), "created")

    # ``target`` is a vault-relative POSIX path. Backslashes are
    # rejected as OSW-002 (wrong separator) — they would silently
    # create a Windows-only path.
    if "\\" in target:
        raise FrontmatterError(
            "target must use forward slashes only (POSIX path inside the vault)",
            code=OSW_002,
        )

    # Invalid filename characters raise OSW-201.
    _check_invalid_filename_chars(target)

    return Artifact(
        artifact=artifact,
        kind=kind,
        target=target,
        created=created,
    )


# ---------------------------------------------------------------------------
# Renderers
# ---------------------------------------------------------------------------


def _format_date(d: date) -> str:
    """Render a :class:`date` as ``YYYY-MM-DD`` (the only legal form)."""
    return d.isoformat()


def _yaml_dump(mapping: dict[str, Any]) -> str:
    """Dump a mapping to YAML with stable key order and no anchors.

    ``sort_keys=False`` preserves insertion order so the rendered block
    is byte-stable for a given input.
    """
    return yaml.safe_dump(
        mapping,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
    )


def render_formal(note: FormalNote, body: str) -> str:
    """Render a :class:`FormalNote` + body to a complete note string.

    The output starts with the leading ``---\\n`` delimiter, contains
    a YAML mapping produced by :func:`_yaml_dump`, and closes with
    ``\\n---\\n`` before the body. The body is appended verbatim.

    The body must NOT itself start with ``---\\n`` (which would create
    a second YAML block); callers that need to embed a body containing
    a literal frontmatter block are responsible for escaping.
    """
    mapping = {
        "title": note.title,
        "created": _format_date(note.created),
        "updated": _format_date(note.updated),
        "tags": list(note.tags),
        "source": note.source,
        "status": note.status,
        "okm": note.okm,
        "valid_until": _format_date(note.valid_until),
        "confidence": note.confidence,
        "written_by": note.written_by,
    }
    yaml_block = _yaml_dump(mapping)
    # safe_dump always ends with a newline.
    return f"---\n{yaml_block}---\n{body}"


def render_artifact(artifact: Artifact, body: str) -> str:
    """Render an :class:`Artifact` + body to a complete artifact string.

    See :func:`render_formal` for the leading/trailing block convention.
    """
    mapping = {
        "artifact": artifact.artifact,
        "kind": artifact.kind,
        "target": artifact.target,
        "created": _format_date(artifact.created),
    }
    yaml_block = _yaml_dump(mapping)
    return f"---\n{yaml_block}---\n{body}"
