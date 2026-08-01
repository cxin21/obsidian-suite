#!/usr/bin/env python3
r"""obsidian-suite PostToolUse:Write hook (P6).

Reads stdin JSON describing a Write tool call. When the tool succeeded
AND a vault note was written with parseable frontmatter, emits a
``hookSpecificOutput.additionalContext`` reminder so the operator's
skill prose runs ``obsidian-suite:lifecycle`` (re-classify into PARA)
and ``obsidian-suite:link`` (find/create wikilink suggestions).

The hook itself does NOT classify or link. It surfaces
``classification_invoked: true`` and ``link_invoked: true`` in the
``lifecycle_event`` payload so the skill prose knows to invoke both.

Diagnostic code: ``OSL-001``.

Behavior contract:

* ``tool_response.success`` is False → echo stdin, exit 0 (advisory).
* stdin is malformed (not JSON / not a mapping) → echo stdin, exit 0.
* ``tool_input.file_path`` missing or empty → echo stdin, exit 0.
* ``tool_input.content`` is not a string → echo stdin, exit 0.
* Leading frontmatter parses cleanly → emit additionalContext with
  ``frontmatter_summary`` (a stable subset of fields), the ticket id
  from the ``obsidian_suite`` envelope (if any), and the diagnostic
  code. Skill prose will then drive the lifecycle + link sub-skills.
* Frontmatter raises :class:`FrontmatterError` → fall back to an
  empty ``frontmatter_summary`` and emit the reminder anyway. The
  brief pins the reminder regardless of parse cleanliness so the
  skill prose always sees the lifecycle + link prompt.
"""

from __future__ import annotations

import json
import sys
from typing import Any

from hooks.lib.frontmatter import (
    FrontmatterError,
    parse_leading_frontmatter,
)

# ---------------------------------------------------------------------------
# Diagnostic code owned by this script
# ---------------------------------------------------------------------------

OSL_001: str = "OSL-001"  # post-write lifecycle reminder

# ---------------------------------------------------------------------------
# Frontmatter summary whitelist (stable across renders)
# ---------------------------------------------------------------------------

_FRONTMATTER_SUMMARY_FIELDS: tuple[str, ...] = (
    "title",
    "created",
    "updated",
    "status",
    "okm",
    "tags",
    "source",
    "artifact",
    "kind",
    "target",
    "valid_until",
)


# ---------------------------------------------------------------------------
# Stdin parsing
# ---------------------------------------------------------------------------


def _load_stdin() -> tuple[str, dict[str, Any] | None]:
    """Read stdin; return ``(raw_text, parsed_dict_or_none)``.

    Malformed / non-mapping inputs collapse to ``(raw, None)`` so the
    caller can echo stdin.
    """
    raw = sys.stdin.read()
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return raw, None
    if not isinstance(data, dict):
        return raw, None
    return raw, data


def _tool_response_success(data: dict[str, Any]) -> bool:
    """Return True only when ``tool_response.success`` is truthy."""
    response = data.get("tool_response")
    if not isinstance(response, dict):
        return False
    return bool(response.get("success", False))


def _tool_input(data: dict[str, Any]) -> dict[str, Any]:
    """Return ``data['tool_input']`` or an empty dict."""
    out = data.get("tool_input")
    return out if isinstance(out, dict) else {}


def _ticket_id(data: dict[str, Any]) -> str | None:
    """Return the presented ticket id from the ``obsidian_suite`` envelope."""
    env = data.get("obsidian_suite")
    if not isinstance(env, dict):
        return None
    ticket = env.get("ticket_id")
    return ticket if isinstance(ticket, str) and ticket else None


def _frontmatter_summary(parsed: dict[str, Any] | None) -> dict[str, Any]:
    """Return a stable subset of parsed frontmatter for the reminder payload.

    Date and datetime values are coerced to ISO-8601 strings so the
    payload round-trips through :func:`json.dumps` (raw ``date`` /
    ``datetime`` objects are not JSON-serializable).
    """
    if not isinstance(parsed, dict):
        return {}
    out: dict[str, Any] = {}
    for field in _FRONTMATTER_SUMMARY_FIELDS:
        if field in parsed:
            value = parsed[field]
            # Coerce tuples to lists so the JSON payload is portable
            # across Python versions (tuples would serialize fine, but
            # the consumer of additionalContext is downstream code).
            if isinstance(value, tuple):
                value = list(value)
            # date / datetime → ISO 8601 string for JSON compatibility.
            try:
                from datetime import date as _date, datetime as _datetime

                if isinstance(value, (_date, _datetime)):
                    value = value.isoformat()
            except ImportError:
                pass
            out[field] = value
    return out


# ---------------------------------------------------------------------------
# Output construction
# ---------------------------------------------------------------------------


def _build_additional_context(
    note_path: str,
    ticket_id: str | None,
    summary: dict[str, Any],
) -> dict[str, Any]:
    """Build the structured ``hookSpecificOutput.additionalContext`` JSON."""
    msg = (
        "obsidian-suite post-write lifecycle: a vault note was just written. "
        "Run `obsidian-suite:lifecycle` (re-classify into the right PARA "
        "bucket) AND `obsidian-suite:link` (find/create wikilink "
        "suggestions) BEFORE responding to the operator. Diagnostic: "
        "OSL-001."
    )
    return {
        "hookSpecificOutput": {
            "hookEventName": "PostToolUse",
            "additionalContext": msg,
            "lifecycle_event": {
                "event": "post_write_lifecycle",
                "note_path": note_path,
                "ticket_id": ticket_id,
                "frontmatter_summary": summary,
                "classification_invoked": True,
                "link_invoked": True,
                "diagnostic_code": OSL_001,
            },
        }
    }


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> int:
    """Read stdin, emit ``additionalContext`` on a successful vault Write."""
    raw, data = _load_stdin()
    if data is None:
        # Malformed / non-mapping stdin → echo stdin (advisory only).
        sys.stdout.write(raw)
        return 0

    if not _tool_response_success(data):
        # The Write did not succeed → no reminder.
        sys.stdout.write(raw)
        return 0

    tool_input = _tool_input(data)
    note_path = tool_input.get("file_path")
    if not isinstance(note_path, str) or not note_path:
        sys.stdout.write(raw)
        return 0

    content = tool_input.get("content")
    if not isinstance(content, str):
        sys.stdout.write(raw)
        return 0

    # Parse the leading frontmatter; fall back to an empty summary on
    # any error so the reminder is still surfaced. The brief pins the
    # reminder regardless of parse cleanliness.
    parsed: dict[str, Any] | None
    try:
        parsed = parse_leading_frontmatter(content)
    except FrontmatterError:
        parsed = None
    except Exception:
        # Defensive: never fail closed on PostToolUse.
        parsed = None

    summary = _frontmatter_summary(parsed)
    ticket_id = _ticket_id(data)
    sys.stdout.write(
        json.dumps(
            _build_additional_context(
                note_path=note_path,
                ticket_id=ticket_id,
                summary=summary,
            )
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())