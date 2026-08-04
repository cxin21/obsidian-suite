#!/usr/bin/env python3
"""PreToolUse:Skill adapter for explicit capability-scoped markers."""

import json
import os
import secrets
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import policy as governance_policy
import state


SKILL_CAPABILITIES = {
    "obsidian-suite:writing": "writing",
    "obsidian-suite:lifecycle": "lifecycle",
    "obsidian-suite:link": "link",
    "obsidian-suite:rollback": "rollback",
}


def _result(capability, target, reason_codes, event_id):
    try:
        policy_version = governance_policy.load_policy("")["policy_version"]
    except (OSError, TypeError, ValueError, KeyError):
        policy_version = None
    governance = {
        "decision": "allow",
        "reason_codes": reason_codes,
        "policy_version": policy_version,
        "capability": capability,
        "target": target,
        "event_id": event_id,
    }
    return json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "allow",
                "permissionDecisionReason": ",".join(reason_codes)
                or "capability dropped",
            },
            "governance": governance,
        },
        ensure_ascii=False,
    )


def main():
    raw = sys.stdin.read()
    try:
        data = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        sys.stdout.write(raw)
        return 0
    tool_input = data.get("tool_input") or {}
    capability = SKILL_CAPABILITIES.get(tool_input.get("skill", ""))
    if not capability:
        sys.stdout.write(raw)
        return 0

    targets = tool_input.get("allowed_targets") or []
    target = targets[0] if isinstance(targets, list) and targets else None
    event_id = "gov-" + secrets.token_hex(16)
    reasons = []
    try:
        state.drop_capability(
            capability,
            tool_input.get("manifest_id"),
            tool_input.get("allowed_targets"),
        )
        state.log_event(
            {
                "event": "capability_dropped",
                "event_id": event_id,
                "capability": capability,
                "target": target,
            }
        )
    except (OSError, ValueError) as exc:
        reasons = ["capability_not_dropped:" + str(exc)]
    sys.stdout.write(_result(capability, target, reasons, event_id))
    return 0


if __name__ == "__main__":
    sys.exit(main())
