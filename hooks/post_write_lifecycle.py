#!/usr/bin/env python3
r"""obsidian-suite PostToolUse:Write hook (P6).

Reads stdin JSON describing a Write tool call. When the tool succeeded
AND the written path sits inside the configured vault
(``OBSIDIAN_VAULT_ROOT``), and the leading frontmatter parses cleanly,
emits a ``hookSpecificOutput.additionalContext`` reminder so the
operator's skill prose runs ``obsidian-suite:lifecycle`` (re-classify
into PARA) and ``obsidian-suite:link`` (find/create wikilink
suggestions).

The hook itself does NOT classify or link. It surfaces
``classification_invoked: true`` and ``link_invoked: true`` in the
``lifecycle_event`` payload so the skill prose knows to invoke both.

Diagnostic code: ``OSL-001``.

Behavior contract:

* ``tool_response.success`` is False → echo stdin, exit 0 (advisory).
* stdin is malformed (not JSON / not a mapping) → echo stdin, exit 0.
* ``tool_input.file_path`` missing or empty → echo stdin, exit 0.
* ``tool_input.content`` is not a string → echo stdin, exit 0.
* ``OBSIDIAN_VAULT_ROOT`` unset / unreadable → echo stdin, exit 0
  (fail-open: the hook cannot classify without a configured vault
  root, so it declines to surface a misleading reminder).
* Path classifies as ``VAULT_FORMAL`` or ``VAULT_ARTIFACT`` →
  parse leading frontmatter; emit additionalContext with the
  ``frontmatter_summary`` (a stable subset of fields), the ticket id
  from the ``obsidian_suite`` envelope (if any), and OSL-001.
* Path classifies as anything else (``NON_VAULT``, ``VAULT_INTERNAL``)
  → echo stdin, exit 0. The reminder is vault-scoped — plugin-repo
  edits, scratch buffers, ``.obsidian/`` config writes, etc. must
  NOT trigger a lifecycle/link prompt.
* Frontmatter raises :class:`FrontmatterError` → fall back to an
  empty ``frontmatter_summary`` and still emit the reminder for
  vault paths.

.. note::

    Per the C-2 fix (review round 1/5): the previous implementation
    fired on every successful Write regardless of target path. That
    polluted non-vault writes (the plugin's own source files, readme
    updates, code editor scratch buffers, ...) with a misleading
    "run obsidian-suite:lifecycle / link" prompt. The hook now consults
    :func:`hooks.lib.canonical_path.classify` against the configured
    ``OBSIDIAN_VAULT_ROOT`` and only ``VAULT_FORMAL`` /
    ``VAULT_ARTIFACT`` paths trigger the reminder.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from hooks.lib.canonical_path import (
    VaultCategory,
    classify,
    configure_vault_root,
    normalize,
)
from hooks.lib.frontmatter import (
    FrontmatterError,
    parse_leading_frontmatter,
)

# ---------------------------------------------------------------------------
# Diagnostic code owned by this script
# ---------------------------------------------------------------------------

OSL_001: str = "OSL-001"  # post-write lifecycle reminder

#: Vault root env knob (matches ``hooks.json`` wiring + pre_write_guard).
ENV_VAULT_ROOT: str = "OBSIDIAN_VAULT_ROOT"

#: Categories that trigger the lifecycle/link reminder. ``NON_VAULT``
#: (writes outside the vault) and ``VAULT_INTERNAL`` (``.obsidian/``
#: config) deliberately do NOT trigger — they are not notes the
#: lifecycle / link skills should operate on.
_TRIGGER_CATEGORIES: frozenset[VaultCategory] = frozenset(
    {VaultCategory.VAULT_FORMAL, VaultCategory.VAULT_ARTIFACT}
)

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
                from datetime import date as _date
                from datetime import datetime as _datetime

                if isinstance(value, (_date, _datetime)):
                    value = value.isoformat()
            except ImportError:
                pass
            out[field] = value
    return out


# ---------------------------------------------------------------------------
# Vault scope
# ---------------------------------------------------------------------------


def _classify_target(note_path: str) -> VaultCategory:
    """Classify ``note_path`` against the configured ``OBSIDIAN_VAULT_ROOT``.

    Returns :class:`NON_VAULT` when the vault root env is unset / empty
    or the canonical-path layer fails to configure. Failure modes:

    * ``OBSIDIAN_VAULT_ROOT`` empty or unset → ``NON_VAULT``
      (fail-open: the hook cannot make a scope decision).
    * ``OBSIDIAN_VAULT_ROOT`` is a non-``Path`` string or a relative
      path → :class:`NON_VAULT` (same defensive default).
    * Path resolves outside the vault → ``NON_VAULT``.

    The configured root is **local** to this call — the module-level
    ``canonical_path._VAULT_ROOT`` global is reset by the test suite
    and would otherwise leak state across subprocess invocations. We
    therefore clear it before each :func:`configure_vault_root` so
    re-invocations in the same process are deterministic.
    """
    import hooks.lib.canonical_path as _cp

    env_root = os.environ.get(ENV_VAULT_ROOT)
    if not env_root:
        return VaultCategory.NON_VAULT
    try:
        root = Path(env_root).resolve()
    except (OSError, RuntimeError, ValueError):
        return VaultCategory.NON_VAULT
    if not root.is_absolute():
        return VaultCategory.NON_VAULT

    # Reset the module-level vault root so a previous call's
    # configuration does not leak into this invocation. Without this,
    # a second ``configure_vault_root`` would still work (it just
    # overwrites), but the explicit reset documents the intent and
    # makes the failure mode obvious if ``configure_vault_root``
    # itself raises.
    _cp._VAULT_ROOT = None
    try:
        configure_vault_root(root)
    except (TypeError, ValueError):
        return VaultCategory.NON_VAULT
    canonical = normalize(note_path)
    return classify(canonical)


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
    """Read stdin; emit ``additionalContext`` on a successful vault Write.

    The hook echoes stdin on every non-vault path (including tool
    failures, malformed stdin, and writes outside
    ``OBSIDIAN_VAULT_ROOT``). Only ``VAULT_FORMAL`` /
    ``VAULT_ARTIFACT`` writes surface the lifecycle + link prompt.
    """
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

    # C-2 scope guard: non-vault / internal writes never trigger.
    category = _classify_target(note_path)
    if category not in _TRIGGER_CATEGORIES:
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
