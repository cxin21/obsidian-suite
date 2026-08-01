#!/usr/bin/env python3
r"""obsidian-suite PreCompact hook (P7).

Reads stdin JSON describing the upcoming compaction. When the plugin's
own working tree has uncommitted critical-path changes
(``CLAUDE.md``, ``hooks/hooks.json``, ``MEMORY.md``,
``*.obsidian-suite/**/SKILL.md``) WITHOUT a matching decision note
dated today under the operator's vault
``00-Inbox/processed/decision-YYYY-MM-DD-*.md``, emits
``hookSpecificOutput.additionalContext`` listing the unresolved
changes.

Diagnostic code: ``OSL-020``. Exit 0 — advisory only. Compaction
proceeds either way; the reminder exists so the operator does not
forget to write the decision note before context is lost.

Behavior contract:

* stdin is malformed / non-mapping → echo stdin, exit 0.
* No critical changes detected → echo stdin, exit 0.
* Critical changes detected and no covering decision note today →
  emit additionalContext with the unresolved change paths. Exit 0.
* Critical changes detected AND a decision note dated today exists →
  echo stdin, exit 0 (note covers the changes; advisory fires only
  when the note is missing).
"""

from __future__ import annotations

import json
import os
import sys
from datetime import date
from pathlib import Path
from typing import Any

from hooks.lib.critical_changes import (
    OSL_020,
    CriticalChange,
    resolve_plugin_root,
    unresolved_critical_changes,
)

# ---------------------------------------------------------------------------
# Env knobs
# ---------------------------------------------------------------------------

ENV_VAULT_ROOT: str = "OBSIDIAN_VAULT_ROOT"


# ---------------------------------------------------------------------------
# Vault-root resolution
# ---------------------------------------------------------------------------


def _vault_root() -> Path | None:
    """Return the operator's vault root from ``OBSIDIAN_VAULT_ROOT`` (or None)."""
    env = os.environ.get(ENV_VAULT_ROOT)
    if not env:
        return None
    return Path(env)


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


# ---------------------------------------------------------------------------
# Output construction
# ---------------------------------------------------------------------------


def _build_additional_context(
    changes: list[CriticalChange], today: date
) -> dict[str, Any]:
    """Build the structured ``hookSpecificOutput.additionalContext`` JSON."""
    change_paths = [c.rel_path for c in changes]
    msg = (
        f"obsidian-suite PreCompact: {len(changes)} critical-path change(s) "
        f"lack a decision note for {today.isoformat()}. Create one or "
        "more notes at `00-Inbox/processed/decision-"
        f"{today.isoformat()}-*.md` BEFORE compaction completes. "
        "Diagnostic: OSL-020."
    )
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreCompact",
            "additionalContext": msg,
            "precompact_event": {
                "event": "pre_compact_decisions",
                "unresolved_changes": change_paths,
                "today": today.isoformat(),
                "diagnostic_code": OSL_020,
            },
        }
    }


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> int:
    """Read stdin; emit additionalContext when changes are unresolved."""
    raw, data = _load_stdin()
    if data is None:
        sys.stdout.write(raw)
        return 0

    plugin_root = resolve_plugin_root()
    vault = _vault_root()
    today = date.today()
    changes = unresolved_critical_changes(plugin_root, vault, today)

    if not changes:
        sys.stdout.write(raw)
        return 0

    sys.stdout.write(json.dumps(_build_additional_context(changes, today)))
    return 0


if __name__ == "__main__":
    sys.exit(main())