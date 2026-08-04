#!/usr/bin/env python3
"""Stop hook emits a read-only session governance summary."""

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import config
import datetime
import maintenance
import moc
import policy
import recall
import snapshot_service
import state
from vault_context import resolve_vault_context


def _count(events, names):
    return sum(
        1
        for event in events
        if isinstance(event, dict) and event.get("event") in names
    )


def _applied_manifest_count(events):
    named = {"manifest_applied", "applied_manifest", "governance_manifest_applied"}
    return sum(
        1
        for event in events
        if isinstance(event, dict)
        and (
            event.get("event") in named
            or (event.get("event") == "applied" and bool(event.get("manifest_id")))
        )
    )


def _vault_summary(root, events):
    try:
        context = resolve_vault_context([root])
        contract = policy.load_policy_contract(context)
        snapshot_result = snapshot_service.get_snapshot(
            context,
            contract,
            snapshot_service.SnapshotBudget(
                max_files_scanned=10000,
                max_bytes_read=50 * 1024 * 1024,
                max_wall_time_ms=5000,
                max_result_items=10000,
            ),
        )
        snapshot = recall.build_vault_snapshot(
            root,
            snapshot_result=snapshot_result,
            policy_status=snapshot_result.policy_status,
        )
        active_count = sum(
            1
            for meta in snapshot["notes"].values()
            if not meta.get("malformed") and meta.get("status") in {"active", "draft"}
        )
        packet = recall.recall(
            root,
            {"intent": "recall", "keywords": [], "missing_context": []},
            limit=recall.READ_BUDGET,
            snapshot_result=snapshot_result,
            policy_status=snapshot_result.policy_status,
        )
        index = moc.build_index_plan(
            root,
            snapshot_result=snapshot_result,
            policy_status=snapshot_result.policy_status,
        )
        digest = maintenance.build_maintenance_digest(
            root,
            datetime.date.today().isoformat(),
            limit=10,
            snapshot_result=snapshot_result,
            policy_status=snapshot_result.policy_status,
        )
        canonical_count = len(packet["canonical"])
        coverage = canonical_count / active_count if active_count else 1.0
        advisory_count = sum(
            int((event.get("maintenance") or {}).get("advisory_count", 0))
            for event in events
            if isinstance(event, dict)
        )
        advisory_count += sum(
            1
            for event in events
            if isinstance(event, dict)
            and event.get("event") == "advisory_plan"
            and not event.get("applied")
        )
        return {
            "canonical_recall_coverage": {
                "canonical_count": canonical_count,
                "active_note_count": active_count,
                "coverage": coverage,
                "snapshot_digest": snapshot["snapshot_digest"],
                "snapshot_status": snapshot["snapshot_status"],
            },
            "stale_notes": index["stale_count"],
            "orphan_links": index["orphan_count"],
            "conflict_pairs": index["unresolved_conflicts"],
            "unresolved_wikilinks": index["unresolved_wikilinks"],
            "unapplied_advisory_plans": advisory_count,
            "maintenance_digest": {
                "items": digest.get("items", [])[:10],
                "counts": digest.get("counts", {}),
                "policy_status": digest.get("policy_status", {}),
                "snapshot_digest": digest.get("snapshot_digest", ""),
                "unapplied_proposals": digest.get("unapplied_proposals", 0),
                "read_only": True,
            },
            "snapshot": {
                "status": snapshot_result.status,
                "files_scanned": snapshot_result.files_scanned,
                "bytes_read": snapshot_result.bytes_read,
                "elapsed_ms": snapshot_result.elapsed_ms,
                "snapshot_digest": snapshot_result.snapshot_digest,
                "read_only": True,
            },
        }
    except (OSError, TypeError, ValueError, KeyError, ZeroDivisionError) as exc:
        return {"maintenance_error": str(exc)}


def main():
    try:
        value = state.load_state()
        writes = value.get("writes", [])
        events = value.get("events", [])
        if not isinstance(writes, list):
            writes = []
        if not isinstance(events, list):
            events = []
    except (OSError, TypeError, ValueError):
        writes, events = [], []

    if writes:
        paths = "\n  ".join(
            write.get("path", "") for write in writes[-10:] if isinstance(write, dict)
        )
        sys.stderr.write(
            f"[obsidian-suite] 本会话写入 {len(writes)} 个 vault 笔记：\n  {paths}\n"
        )

    summary = {
        "applied_manifests": _applied_manifest_count(events),
        "blocked": _count(events, {"governance_blocked"}),
        "bypassed": _count(events, {"bypass"}),
        "warned": _count(events, {"governance_warned"}),
    }
    for root in config.resolve_vaults():
        if os.path.isdir(root):
            summary.update(_vault_summary(root, events))
            break
    if any(summary.values()):
        sys.stderr.write(json.dumps(summary, ensure_ascii=False, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
