#!/usr/bin/env python3
r"""obsidian-suite PostToolUse:Edit hook (P6).

Reads stdin JSON describing an Edit tool call. When the edit touched
a critical-path file (``CLAUDE.md``, ``hooks/hooks.json``,
``MEMORY.md``, or ``*.obsidian-suite/**/SKILL.md``), emits
``hookSpecificOutput.additionalContext`` reminding the operator to
create a decision note under
``00-Inbox/processed/decision-YYYY-MM-DD-<topic>.md`` BEFORE
responding.

Diagnostic code: ``OSL-010``. Only advisory — the hook never blocks
or denies; it surfaces a reminder.

Behavior contract:

* stdin is malformed (not JSON / not a mapping) → echo stdin, exit 0.
* ``tool_input.file_path`` missing or empty → echo stdin, exit 0.
* ``file_path`` does not match a critical-path regex → echo stdin,
  exit 0.
* ``file_path`` matches → emit additionalContext with the diagnostic
  code and the file path. Skill prose is responsible for actually
  writing the decision note.
"""

from __future__ import annotations

import json
import sys
from typing import Any

from hooks.lib.critical_changes import (
    OSL_010,
    matches_critical_path,
)

# ---------------------------------------------------------------------------
# Output construction
# ---------------------------------------------------------------------------


def _build_additional_context(rel_path: str) -> dict[str, Any]:
    """Build the structured ``hookSpecificOutput.additionalContext`` JSON."""
    # Normalize once so the payload echoes a clean POSIX-style path.
    # ``removeprefix`` (added in 3.9) strips a single leading ``./`` or ``.\``.
    norm = rel_path.replace("\\", "/")
    while norm.startswith("./") or norm.startswith(".\\"):
        norm = norm[2:]
    msg = (
        f"obsidian-suite post-edit: `{norm}` is a critical-path file. "
        "Create a decision note at "
        "`00-Inbox/processed/decision-YYYY-MM-DD-<topic>.md` BEFORE "
        "responding to the operator. Diagnostic: OSL-010."
    )
    return {
        "hookSpecificOutput": {
            "hookEventName": "PostToolUse",
            "additionalContext": msg,
            "critical_edit_event": {
                "event": "post_edit_critical_rules",
                "file_path": norm,
                "diagnostic_code": OSL_010,
            },
        }
    }


# ---------------------------------------------------------------------------
# Stdin parsing
# ---------------------------------------------------------------------------


def _load_stdin() -> tuple[str, dict[str, Any] | None]:
    """Read stdin; return ``(raw_text, parsed_dict_or_none)``."""
    raw = sys.stdin.read()
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return raw, None
    if not isinstance(data, dict):
        return raw, None
    return raw, data


def _tool_input(data: dict[str, Any]) -> dict[str, Any]:
    """Return ``data['tool_input']`` or an empty dict."""
    out = data.get("tool_input")
    return out if isinstance(out, dict) else {}


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> int:
    """Read stdin; emit additionalContext if ``file_path`` is critical."""
    raw, data = _load_stdin()
    if data is None:
        sys.stdout.write(raw)
        return 0

    tool_input = _tool_input(data)
    file_path = tool_input.get("file_path")
    if not isinstance(file_path, str) or not file_path:
        sys.stdout.write(raw)
        return 0

    if not matches_critical_path(file_path):
        sys.stdout.write(raw)
        return 0

    sys.stdout.write(json.dumps(_build_additional_context(file_path)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
