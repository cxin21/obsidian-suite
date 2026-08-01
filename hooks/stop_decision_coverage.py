#!/usr/bin/env python3
r"""obsidian-suite Stop hook (P7).

Reads stdin JSON describing session end. When the plugin's own working
tree has uncommitted critical-path changes
(``CLAUDE.md``, ``hooks/hooks.json``, ``MEMORY.md``,
``*.obsidian-suite/**/SKILL.md``) WITHOUT a matching decision note
dated today under the operator's vault
``00-Inbox/processed/decision-YYYY-MM-DD-*.md``, the hook *blocks*
session end UNLESS the operator has set
``OBSIDIAN_SUITE_STOP_BYPASS=1``.

Diagnostic code: ``OSL-030`` (block condition).

Behavior contract:

* stdin is malformed / non-mapping → echo stdin, exit 0.
* No critical changes detected → echo stdin, exit 0 (clean stop).
* Critical changes detected AND no covering decision note today
  AND ``OBSIDIAN_SUITE_STOP_BYPASS`` unset → block (exit 0, with
  ``{"decision": "block", "reason": "..."}`` per Claude Code's
  Stop-hook spec, plus an auxiliary ``diagnostic.code = "OSL-030"``).
* Critical changes detected AND bypass IS set → echo stdin, exit 0
  (advisory path = ``_emit_stop_advisory``). No structured payload.
* Critical changes detected AND a covering decision note dated today
  exists → echo stdin, exit 0 (note covers the changes; the block
  condition is not met).

.. note::

    Per the C-1 fix (review round 1/5): the previous implementation
    emitted ``hookSpecificOutput.permissionDecision="block"`` — that
    shape belongs to **PreToolUse**. The Stop-hook spec consumes
    top-level ``{"decision": "block", "reason": "..."}``. Emitting the
    legacy shape caused Claude Code's Stop-handler to ignore the block
    silently. The helpers :func:`_emit_stop_block` and
    :func:`_emit_stop_advisory` centralise the two output paths so
    future contributors cannot re-introduce the drift.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import date
from pathlib import Path

from hooks.lib.critical_changes import (
    ENV_STOP_BYPASS,
    OSL_030,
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


def _load_stdin() -> tuple[str, dict | None]:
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


def _stop_block_reason(changes: list[CriticalChange], today: date) -> str:
    """Build the operator-facing reason string for the Stop block.

    Centralised so the message format stays in lock-step between
    ``_emit_stop_block`` and any future diagnostic logging.
    """
    return (
        f"obsidian-suite Stop: {len(changes)} critical-path change(s) "
        f"lack a decision note for {today.isoformat()}. Create notes at "
        f"`00-Inbox/processed/decision-{today.isoformat()}-*.md` OR set "
        "`OBSIDIAN_SUITE_STOP_BYPASS=1` to override. Diagnostic: OSL-030."
    )


def _emit_stop_block(changes: list[CriticalChange], today: date) -> int:
    """Emit the Claude Code Stop-hook block payload and return 0.

    Shape (per Claude Code's Stop-hook spec, *not* PreToolUse):

    .. code-block:: json

        {
          "decision": "block",
          "reason": "<human-readable explanation>",
          "diagnostic": {
            "code": "OSL-030",
            "unresolved_changes": ["CLAUDE.md", ...],
            "today": "YYYY-MM-DD"
          }
        }

    The auxiliary ``diagnostic`` payload carries the OSL-030 code and
    structured detail for downstream log inspection. The mandatory
    fields are ``decision`` (top-level) and ``reason`` (top-level) —
    those are what Claude Code's Stop handler consumes.
    """
    change_paths = [c.rel_path for c in changes]
    payload = {
        "decision": "block",
        "reason": _stop_block_reason(changes, today),
        "diagnostic": {
            "code": OSL_030,
            "unresolved_changes": change_paths,
            "today": today.isoformat(),
        },
    }
    sys.stdout.write(json.dumps(payload))
    return 0


def _emit_stop_advisory(raw: str) -> int:
    """Emit the advisory path by echoing stdin; return 0.

    The advisory path ("changes exist but the operator has set
    ``OBSIDIAN_SUITE_STOP_BYPASS``") deliberately does NOT emit a
    structured payload. Claude Code's Stop handler can't act on
    ``hookSpecificOutput.additionalContext`` / ``stop_event`` in
    advisory mode, so surfacing those keys earlier invited silent
    consumer-side confusion. Echoing stdin is the same shape used
    for the clean-state path and the malformed-stdin path — three
    ``exit 0`` outcomes, all identical on the wire.
    """
    sys.stdout.write(raw)
    return 0


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> int:
    """Read stdin; block or echo depending on bypass and unresolved state."""
    raw, data = _load_stdin()
    if data is None:
        sys.stdout.write(raw)
        return 0

    plugin_root = resolve_plugin_root()
    vault = _vault_root()
    today = date.today()
    changes = unresolved_critical_changes(plugin_root, vault, today)
    bypass = os.environ.get(ENV_STOP_BYPASS) == "1"

    if changes and not bypass:
        # HARD BLOCK — the documented stop condition is met.
        return _emit_stop_block(changes, today)

    if changes:
        # Bypass set but unresolved changes exist → advisory path
        # (echo stdin). Stop-hook spec doesn't have a "warn" channel,
        # so we deliberately don't pretend to send one.
        return _emit_stop_advisory(raw)

    # Clean state — no critical changes (or all are covered by a
    # decision note from today).
    sys.stdout.write(raw)
    return 0


if __name__ == "__main__":
    sys.exit(main())
