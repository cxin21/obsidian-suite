#!/usr/bin/env python3
"""PreToolUse vault guard with policy validation and scoped capabilities."""

import json
from datetime import date
from dataclasses import asdict
import os
import secrets
import sys

_HOOKS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HOOKS, "lib"))
import config
from event_adapter import normalize_tool_event
import governance as note_governance
import policy as governance_policy
import state
from vault_context import resolve_vault_context


BYPASS_ENV = "OBSIDIAN_BYPASS_SKILL"


def _event_id():
    return "gov-" + secrets.token_hex(16)


def _tool_name(data):
    value = (data.get("tool_name") or "").lower()
    return {"write": "Write", "edit": "Edit", "multiedit": "MultiEdit"}.get(
        value, value
    )


def _target_inputs(tool_name, tool_input):
    if tool_name in {"Write", "Edit"}:
        return [(tool_input.get("file_path", ""), tool_input)]
    if tool_name == "MultiEdit":
        return [
            (edit.get("file_path", ""), edit)
            for edit in (tool_input.get("edits") or [])
            if isinstance(edit, dict)
        ]
    return []


def _operation(tool_name, target):
    if tool_name == "Write":
        return "edit" if os.path.lexists(target) else "create"
    return "edit"


def _requested_capability(data, tool_input, target_input):
    return (
        target_input.get("capability")
        or tool_input.get("capability")
        or data.get("capability")
        or "writing"
    )


def _governance(
    decision,
    reason_codes,
    policy_version,
    capability,
    target,
    event_id,
    policy_digest=None,
    policy_status=None,
    evaluation=None,
    degraded=False,
    evaluation_date=None,
):
    return {
        "decision": decision,
        "reason_codes": list(dict.fromkeys(reason_codes)),
        "policy_version": policy_version,
        "capability": capability,
        "target": target,
        "event_id": event_id,
        "policy_digest": policy_digest,
        "policy_status": policy_status,
        "evaluation": evaluation,
        "degraded": bool(degraded),
        "evaluation_date": evaluation_date,
    }


def _response(governance):
    reason = ",".join(governance["reason_codes"]) or "governance checks passed"
    return json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": governance["decision"],
                "permissionDecisionReason": reason,
            },
            "governance": governance,
        },
        ensure_ascii=False,
    )


def _envelope_metadata(envelope):
    return {
        "event_id": envelope.event_id,
        "batch_id": envelope.batch_id,
        "tool_name": envelope.tool_name,
        "vault_id": envelope.vault_id,
        "mixed_scope": envelope.mixed_scope,
        "mutations": [asdict(mutation) for mutation in envelope.mutations],
    }


def _relative_target(target):
    root = config.vault_root_of(target)
    if not root:
        return ""
    try:
        return os.path.relpath(os.path.abspath(target), root).replace("\\", "/")
    except ValueError:
        return ""


def _read_target(target):
    try:
        with open(target, encoding="utf-8") as handle:
            return handle.read(), None
    except (OSError, UnicodeDecodeError):
        return None, "target_read_failed"


def _apply_edit(content, edit):
    old = edit.get("old_string")
    new = edit.get("new_string")
    if not isinstance(old, str) or not old or not isinstance(new, str):
        return None, "invalid_edit_shape"
    if old not in content:
        return None, "edit_preimage_mismatch"
    if edit.get("replace_all"):
        return content.replace(old, new), None
    return content.replace(old, new, 1), None


def _proposed_targets(tool_name, tool_input, vault_targets):
    if tool_name == "Write":
        target, target_input = vault_targets[0]
        return [(target, target_input, tool_input.get("content") or "", None)]
    if tool_name == "Edit":
        target, target_input = vault_targets[0]
        content, error = _read_target(target)
        if error:
            return [(target, target_input, "", error)]
        proposed, error = _apply_edit(content, target_input)
        return [(target, target_input, proposed or "", error)]

    grouped = []
    positions = {}
    for target, target_input in vault_targets:
        if target not in positions:
            content, error = _read_target(target)
            positions[target] = len(grouped)
            grouped.append([target, target_input, content or "", error])
        item = grouped[positions[target]]
        if item[3] is None:
            item[2], item[3] = _apply_edit(item[2], target_input)
            item[2] = item[2] or ""
    return [tuple(item) for item in grouped]


def _log_decision(event, governance, policy_digest=None, envelope=None):
    entry = {"event": event, **governance}
    if policy_digest:
        entry["policy_digest"] = policy_digest
    if envelope is not None:
        entry.update(_envelope_metadata(envelope))
        entry["event_id"] = envelope.event_id
    state.log_event(entry)


def _bypass(data, proposed, evaluation_date):
    reason = (
        data.get("bypass_reason")
        or os.environ.get("OBSIDIAN_BYPASS_REASON")
        or "OBSIDIAN_BYPASS_SKILL=1"
    )
    actor = (
        data.get("actor")
        or os.environ.get("OBSIDIAN_BYPASS_ACTOR")
        or os.environ.get("USERNAME")
        or os.environ.get("USER")
        or "unknown"
    )
    first = None
    for target, target_input, _, _ in proposed:
        capability = _requested_capability(data, data.get("tool_input") or {}, target_input)
        governance = _governance(
            "allow", ["bypass"], None, capability, target, _event_id(),
            evaluation_date=evaluation_date,
        )
        state.log_event(
            {
                "event": "bypass",
                **governance,
                "reason": str(reason),
                "actor": str(actor),
            }
        )
        first = first or governance
    return first


def main():
    raw = sys.stdin.read()
    try:
        data = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        sys.stdout.write(raw)
        return 0
    tool_input = data.get("tool_input") or {}
    tool_name = _tool_name(data)
    target_inputs = _target_inputs(tool_name, tool_input)
    scope_context = resolve_vault_context()
    configured_targets = [
        item for item in target_inputs if item[0] and config.is_vault_path(item[0])
    ]
    if configured_targets and scope_context.ambiguity:
        target = configured_targets[0][0]
        governance = _governance(
            "deny",
            ["vault_context_ambiguous"] + list(scope_context.ambiguity),
            None,
            _requested_capability(data, tool_input, configured_targets[0][1]),
            target,
            _event_id(),
        )
        try:
            _log_decision("governance_blocked", governance)
        except OSError:
            pass
        sys.stdout.write(_response(governance))
        return 0
    target_scopes = {
        "governed" if config.is_vault_path(target) else "external"
        for target, _ in target_inputs
        if target
    }
    if configured_targets and len(target_scopes) > 1:
        target = configured_targets[0][0]
        governance = _governance(
            "deny",
            ["mixed_scope_batch"],
            None,
            _requested_capability(data, tool_input, configured_targets[0][1]),
            target,
            _event_id(),
        )
        try:
            _log_decision("governance_blocked", governance)
        except OSError:
            pass
        sys.stdout.write(_response(governance))
        return 0
    try:
        envelope = normalize_tool_event(data, vault_context=scope_context)
    except (OSError, TypeError, ValueError, KeyError) as exc:
        if not configured_targets:
            sys.stdout.write(raw)
            return 0
        if os.environ.get(BYPASS_ENV) == "1":
            envelope = None
        else:
            target, target_input = configured_targets[0]
            governance = _governance(
                "deny",
                ["mutation_envelope_invalid:" + str(exc)],
                None,
                _requested_capability(data, tool_input, target_input),
                target,
                _event_id(),
            )
            try:
                _log_decision("governance_blocked", governance)
            except OSError:
                pass
            sys.stdout.write(_response(governance))
            return 0
    if not configured_targets:
        sys.stdout.write(raw)
        return 0
    if envelope is not None and envelope.mixed_scope:
        target = next(
            mutation.target_abs
            for mutation in envelope.mutations
            if mutation.scope == "governed"
        )
        governance = _governance(
            "deny",
            ["mixed_scope_batch"],
            None,
            next(
                mutation.capability
                for mutation in envelope.mutations
                if mutation.scope == "governed"
            ),
            target,
            envelope.event_id,
        )
        governance["batch_id"] = envelope.batch_id
        governance["vault_id"] = envelope.vault_id
        governance["mutations"] = _envelope_metadata(envelope)["mutations"]
        try:
            _log_decision("governance_blocked", governance)
        except OSError:
            pass
        sys.stdout.write(_response(governance))
        return 0
    vault_targets = [
        item for item in target_inputs if item[0] and config.is_vault_path(item[0])
    ]

    evaluation_date = date.today().isoformat()
    proposed = _proposed_targets(tool_name, tool_input, vault_targets)
    if os.environ.get(BYPASS_ENV) == "1":
        try:
            governance = _bypass(data, proposed, evaluation_date)
        except (OSError, TypeError, ValueError):
            target, target_input = vault_targets[0]
            capability = _requested_capability(data, tool_input, target_input)
            governance = _governance(
                "deny",
                ["bypass_event_log_unavailable"],
                None,
                capability,
                target,
                _event_id(),
                evaluation_date=evaluation_date,
            )
        sys.stdout.write(_response(governance))
        return 0

    try:
        contract, policy_warnings = governance_policy.load_policy_with_warnings(
            config.vault_root_of(vault_targets[0][0])
        )
        version = contract["policy_version"]
        digest = governance_policy.policy_digest(contract)
    except (OSError, TypeError, ValueError, KeyError):
        target, target_input = vault_targets[0]
        capability = _requested_capability(data, tool_input, target_input)
        governance = _governance(
            "deny", ["policy_load_failed"], None, capability, target, _event_id(),
            evaluation_date=evaluation_date,
        )
        try:
            _log_decision("governance_blocked", governance)
        except OSError:
            pass
        sys.stdout.write(_response(governance))
        return 0

    checked = []
    for target, target_input, content, reconstruction_error in proposed:
        capability = _requested_capability(data, tool_input, target_input)
        relative = _relative_target(target)
        vault_root = config.vault_root_of(target)
        formal = not relative.startswith("00-Inbox/")
        try:
            source_status = governance_policy.policy_status(
                vault_root, contract, require_source_sync=formal
            )
        except (OSError, TypeError, ValueError, KeyError) as exc:
            message = str(exc)
            prefix = "policy_source_sync_failed:"
            source_errors = (
                message[len(prefix) :].split(",")
                if message.startswith(prefix)
                else ["policy_status_failed"]
            )
            source_status = {
                "ok": False,
                "policy_version": version,
                "policy_digest": digest,
                "errors": source_errors,
                "warnings": list(policy_warnings),
                "read_only": True,
            }
            governance = _governance(
                "deny",
                ["policy_source_blocked"] + source_errors,
                version,
                capability,
                target,
                _event_id(),
                digest,
                source_status,
                None,
                False,
                evaluation_date,
            )
            try:
                _log_decision("policy_source_blocked", governance, digest)
            except OSError:
                pass
            sys.stdout.write(_response(governance))
            return 0

        evaluation = note_governance.evaluate_note(
            relative, content, contract, as_of=evaluation_date
        )
        if reconstruction_error:
            evaluation["validation"]["hard_errors"].insert(0, reconstruction_error)
            evaluation["reason_codes"].insert(0, reconstruction_error)
            evaluation["decision"] = "block"
            evaluation["authority"] = {
                "status": "needs_repair",
                "canonical": False,
            }
        degraded = bool(source_status.get("errors")) and not formal
        if degraded and evaluation["authority"].get("status") in {
            "canonical",
            "canonical_candidate",
        }:
            evaluation["validation"]["hard_errors"].append(
                "degraded_capture_canonical_forbidden"
            )
            evaluation["reason_codes"].append(
                "degraded_capture_canonical_forbidden"
            )
            evaluation["decision"] = "block"
            evaluation["authority"] = {
                "status": "needs_repair",
                "canonical": False,
            }
        checked.append(
            (
                target,
                target_input,
                capability,
                evaluation,
                source_status,
                degraded,
            )
        )
        if evaluation["decision"] in {"block", "repair"}:
            governance = _governance(
                "deny",
                evaluation["reason_codes"],
                version,
                capability,
                target,
                _event_id(),
                digest,
                source_status,
                evaluation,
                degraded,
                evaluation_date,
            )
            try:
                _log_decision("governance_blocked", governance, digest)
            except OSError:
                pass
            sys.stdout.write(_response(governance))
            return 0

    for target, target_input, capability, evaluation, source_status, degraded in checked:
        operation = _operation(tool_name, target)
        if not state.has_capability(capability, target, operation):
            governance = _governance(
                "deny",
                ["capability_required:" + capability + ":" + operation],
                version,
                capability,
                target,
                _event_id(),
                digest,
                source_status,
                evaluation,
                degraded,
                evaluation_date,
            )
            try:
                _log_decision("governance_blocked", governance, digest)
            except OSError:
                pass
            sys.stdout.write(_response(governance))
            return 0

    warnings = list(policy_warnings)
    for _, _, _, evaluation, source_status, _ in checked:
        warnings.extend(source_status.get("warnings") or [])
        warnings.extend(source_status.get("errors") or [])
        warnings.extend(evaluation.get("reason_codes") or [])
    warnings = list(dict.fromkeys(warnings))
    (
        first_target,
        _,
        first_capability,
        first_evaluation,
        first_source_status,
        first_degraded,
    ) = checked[0]
    governance = _governance(
        "allow",
        warnings,
        version,
        first_capability,
        first_target,
        _event_id(),
        digest,
        first_source_status,
        first_evaluation,
        first_degraded,
        evaluation_date,
    )
    if warnings:
        try:
            _log_decision("governance_warned", governance, digest, envelope)
        except OSError:
            governance["decision"] = "deny"
            governance["reason_codes"] = ["governance_event_log_unavailable"]
            sys.stdout.write(_response(governance))
            return 0
    else:
        try:
            _log_decision("governance_allowed", governance, digest, envelope)
        except OSError:
            governance["decision"] = "deny"
            governance["reason_codes"] = ["governance_event_log_unavailable"]
            sys.stdout.write(_response(governance))
            return 0
    for target, _, _, _, _, _ in checked:
        state.log_write(target)
    sys.stdout.write(_response(governance))
    return 0


if __name__ == "__main__":
    sys.exit(main())
