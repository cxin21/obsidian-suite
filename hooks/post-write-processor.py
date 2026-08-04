#!/usr/bin/env python3
"""PostToolUse:Write records an immutable governance observation and write log."""

import json
import datetime
import os
import secrets
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import config
from context import normalize_quadrant
import effect_observer
from event_adapter import envelope_from_metadata
import freshness
import governance as note_governance
import linker
import maintenance
import policy as governance_policy
import recall
import snapshot_service
import state
from vault_context import resolve_vault_context


INBOX_UNPROCESSED = "/00-Inbox/unprocessed/"


def _relative_target(file_path):
    root = config.vault_root_of(file_path)
    if not root:
        return ""
    try:
        return os.path.relpath(os.path.abspath(file_path), root).replace("\\", "/")
    except ValueError:
        return ""


def _content(tool_input, file_path):
    supplied = tool_input.get("content")
    if isinstance(supplied, str):
        return supplied
    try:
        with open(file_path, encoding="utf-8") as handle:
            return handle.read()
    except (OSError, UnicodeDecodeError):
        return ""


def _maintenance(
    vault_root,
    relative,
    evaluation_date,
    snapshot_result=None,
    policy_status=None,
):
    suggestions = []
    freshness_item = None
    conflicts = []
    snapshot_digest = ""
    try:
        suggestions = linker.suggest_links(
            vault_root,
            relative,
            limit=5,
            snapshot_result=snapshot_result,
            policy_status=policy_status,
        ) if snapshot_result is not None else linker.suggest_links(vault_root, relative, limit=5)
    except (OSError, TypeError, ValueError, KeyError):
        suggestions = []
    try:
        report = freshness.scan_freshness(
            vault_root,
            evaluation_date,
            snapshot_result=snapshot_result,
            policy_status=policy_status,
        ) if snapshot_result is not None else freshness.scan_freshness(vault_root, evaluation_date)
        freshness_item = next(
            (item for item in report["items"] if item["path"] == relative), None
        )
    except (OSError, TypeError, ValueError, KeyError):
        freshness_item = None
    try:
        conflicts = [
            item
            for item in (
                freshness.find_conflicts(
                    vault_root,
                    snapshot_result=snapshot_result,
                    policy_status=policy_status,
                ) if snapshot_result is not None else freshness.find_conflicts(vault_root)
            )
            if relative in item.get("paths", [])
        ]
    except (OSError, TypeError, ValueError, KeyError):
        conflicts = []
    if snapshot_result is not None:
        snapshot_digest = getattr(snapshot_result, "snapshot_digest", "") or ""
    else:
        try:
            snapshot_digest = recall.build_vault_snapshot(vault_root)["snapshot_digest"]
        except (OSError, TypeError, ValueError, KeyError):
            snapshot_digest = ""
    try:
        if snapshot_result is not None:
            digest = maintenance.build_maintenance_digest(
                vault_root,
                evaluation_date,
                limit=10,
                snapshot_result=snapshot_result,
                policy_status=policy_status,
            )
        else:
            digest = maintenance.build_maintenance_digest(
                vault_root, evaluation_date, limit=10
            )
    except (OSError, TypeError, ValueError, KeyError):
        digest = {
            "items": [],
            "counts": {},
            "policy_status": {},
            "snapshot_digest": snapshot_digest,
            "unapplied_proposals": 0,
            "read_only": True,
        }
    return {
        "link_suggestion_count": sum(
            1 for item in suggestions if item.get("kind") != "moc"
        ),
        "advisory_count": len(suggestions),
        "freshness_status": freshness_item["status"] if freshness_item else "unknown",
        "conflict_count": len(conflicts),
        "snapshot_digest": snapshot_digest,
        "snapshot_status": getattr(snapshot_result, "status", "legacy")
        if snapshot_result is not None
        else "legacy",
        "snapshot_files_scanned": int(getattr(snapshot_result, "files_scanned", 0) or 0)
        if snapshot_result is not None
        else None,
        "snapshot_bytes_read": int(getattr(snapshot_result, "bytes_read", 0) or 0)
        if snapshot_result is not None
        else None,
        "snapshot_elapsed_ms": int(getattr(snapshot_result, "elapsed_ms", 0) or 0)
        if snapshot_result is not None
        else None,
        "maintenance_digest": digest,
        "maintenance_counts": digest.get("counts", {}),
        "unapplied_proposals": digest.get("unapplied_proposals", 0),
    }


def main():
    raw = sys.stdin.read()
    try:
        data = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        sys.stdout.write(raw)
        return 0
    tool_input = data.get("tool_input") or {}
    raw_tool_name = (data.get("tool_name") or "").casefold()
    tool_name = {
        "write": "Write",
        "edit": "Edit",
        "multiedit": "MultiEdit",
    }.get(raw_tool_name, raw_tool_name)
    file_path = tool_input.get("file_path") or ""
    raw_targets = effect_observer._targets(tool_name, tool_input)
    governed_targets = [
        target for target in raw_targets if target and config.is_vault_path(target)
    ]
    if not governed_targets:
        sys.stdout.write(raw)
        return 0

    expected_event = state.find_batch_event(data.get("batch_id", ""))
    persisted_envelope = None
    if expected_event:
        try:
            persisted_envelope = envelope_from_metadata(expected_event)
        except (TypeError, ValueError):
            persisted_envelope = None
    observation_data = dict(data)
    observation_data["tool_name"] = tool_name
    observation, unknowns = effect_observer.observe_tool_effect(
        observation_data,
        expected_event=expected_event,
        envelope=persisted_envelope,
        governed=config.is_vault_path,
    )
    try:
        state.log_event(observation)
        for target, reason in unknowns:
            state.mark_effect_unknown(observation["batch_id"], reason, target)
    except (OSError, TypeError, ValueError):
        pass
    if tool_name in {"Edit", "MultiEdit"}:
        for target in dict.fromkeys(governed_targets):
            state.log_write(target)
        normalized = (governed_targets[0] if governed_targets else file_path).replace("\\", "/")
        if INBOX_UNPROCESSED in normalized:
            sys.stderr.write(
                "[obsidian-suite] Mutation in 00-Inbox/unprocessed; "
                "use Skill(obsidian-suite:lifecycle) for reviewed PARA routing.\n"
            )
        sys.stdout.write(raw)
        return 0

    if not file_path:
        file_path = governed_targets[0]

    evaluation_date = datetime.date.today().isoformat()
    state.log_write(file_path)
    try:
        contract, policy_warnings = governance_policy.load_policy_with_warnings(
            config.vault_root_of(file_path)
        )
        vault_root = config.vault_root_of(file_path)
        source_sync_status = governance_policy.policy_status(
            vault_root, contract, require_source_sync=False
        )
        snapshot_result = None
        snapshot_policy_status = None
        try:
            snapshot_context = resolve_vault_context([vault_root])
            snapshot_contract = governance_policy.load_policy_contract(snapshot_context)
            snapshot_result = snapshot_service.get_snapshot(
                snapshot_context,
                snapshot_contract,
                snapshot_service.SnapshotBudget(
                    max_files_scanned=2000,
                    max_bytes_read=20 * 1024 * 1024,
                    max_wall_time_ms=1500,
                    max_result_items=2000,
                ),
            )
            snapshot_policy_status = snapshot_result.policy_status
        except (OSError, TypeError, ValueError, KeyError):
            snapshot_result = None
        content = _content(tool_input, file_path)
        relative = _relative_target(file_path)
        decision_result = note_governance.evaluate_note(
            relative, content, contract, as_of=evaluation_date
        )
        validation = decision_result["validation"]
        route = decision_result["route"]
        maintenance = _maintenance(
            vault_root,
            relative,
            evaluation_date,
            snapshot_result=snapshot_result,
            policy_status=snapshot_policy_status,
        )
        quadrant = decision_result["quadrant"]
        supplied_quadrant = data.get("quadrant") or tool_input.get("quadrant")
        normalized_supplied_quadrant = None
        if supplied_quadrant:
            try:
                normalized_supplied_quadrant = normalize_quadrant(supplied_quadrant)
            except ValueError:
                pass
        quadrant_mismatch = bool(
            normalized_supplied_quadrant
            and normalized_supplied_quadrant != quadrant
        )
        reason_codes = list(
            dict.fromkeys(
                list(policy_warnings)
                + list(source_sync_status.get("errors") or [])
                + list(source_sync_status.get("warnings") or [])
                + list(decision_result.get("reason_codes") or [])
                + (["supplied_quadrant_mismatch"] if quadrant_mismatch else [])
            )
        )
        event = {
            "event": "governance_post_write",
            "event_id": "gov-" + secrets.token_hex(16),
            "decision": decision_result["decision"],
            "decision_result": decision_result,
            "reason_codes": reason_codes,
            "policy_version": contract["policy_version"],
            "policy_digest": decision_result["policy_digest"],
            "capability": (
                tool_input.get("capability") or data.get("capability") or "writing"
            ),
            "target": file_path,
            "route_decision": route,
            "route_rule": route["rule_id"],
            "validator_result": validation,
            "authority_status": decision_result["authority"]["status"],
            "freshness_result": decision_result["lifecycle"],
            "source_sync_status": source_sync_status,
            "maintenance": maintenance,
            "snapshot_digest": maintenance["snapshot_digest"],
            "quadrant": quadrant,
            "supplied_quadrant": normalized_supplied_quadrant,
            "quadrant_mismatch": quadrant_mismatch,
            "evaluation_date": evaluation_date,
        }
        state.log_event(event)
    except (OSError, TypeError, ValueError, KeyError) as exc:
        sys.stderr.write("[obsidian-suite] governance post-write log failed: " + str(exc) + "\n")

    normalized = file_path.replace("\\", "/")
    if INBOX_UNPROCESSED in normalized:
        sys.stderr.write(
            "[obsidian-suite] New note in 00-Inbox/unprocessed; "
            "use Skill(obsidian-suite:lifecycle) for reviewed PARA routing.\n"
        )
    sys.stdout.write(raw)
    return 0


if __name__ == "__main__":
    sys.exit(main())
