"""Deterministic, read-only maintenance proposals for the governed vault."""

import hashlib
import json

import freshness
import linker
import moc
import recall


PRIORITIES = {
    "conflict": 100,
    "invalid_canonical": 90,
    "source_policy_drift": 85,
    "stale": 80,
    "orphan_link": 70,
    "unresolved_link": 70,
    "duplicate": 60,
    "moc_opportunity": 30,
    "low_confidence": 20,
    "link": 20,
}


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _item_id(snapshot_digest, kind, target, reason_code, evidence):
    material = _canonical(
        {
            "snapshot_digest": snapshot_digest,
            "kind": kind,
            "target": target,
            "reason_code": reason_code,
            "evidence": evidence,
        }
    )
    return "maint-" + hashlib.sha256(material.encode("utf-8")).hexdigest()[:24]


def _requires_confirmation(kind):
    return kind in {"conflict", "supersede", "archive", "source_policy_drift"}


def _proposal(snapshot_digest, kind, target, reason_code, evidence, action):
    return {
        "item_id": _item_id(snapshot_digest, kind, target, reason_code, evidence),
        "kind": kind,
        "priority": PRIORITIES[kind],
        "target": target,
        "reason_code": reason_code,
        "evidence": evidence,
        "recommended_action": action,
        "requires_confirmation": _requires_confirmation(kind),
    }


def _note_evidence(meta):
    return {
        "path": meta.get("path"),
        "content_sha256": meta.get("content_sha256"),
        "validation_status": meta.get("validation_status"),
        "route_status": meta.get("route_status"),
        "authority_status": meta.get("authority_status"),
        "freshness_status": meta.get("freshness_status"),
        "reason_codes": sorted(set(meta.get("reason_codes") or [])),
    }


def _add_note_items(items, snapshot_digest, meta):
    evidence = _note_evidence(meta)
    path = meta.get("path", "")
    reasons = set(meta.get("reason_codes") or [])
    if meta.get("validation_status") == "invalid" and meta.get("authority_status") in {
        "canonical",
        "canonical_candidate",
    }:
        items.append(
            _proposal(
                snapshot_digest,
                "invalid_canonical",
                path,
                "invalid_canonical",
                evidence,
                "review schema errors before relying on this note",
            )
        )
    if meta.get("freshness_status") == "stale":
        items.append(
            _proposal(
                snapshot_digest,
                "stale",
                path,
                "stale_dated_note",
                evidence,
                "review freshness and prepare an accepted manifest if an update is needed",
            )
        )
    if "orphan_link" in reasons:
        items.append(
            _proposal(
                snapshot_digest,
                "orphan_link",
                path,
                "orphan_link",
                evidence,
                "inspect the unresolved link and propose a bounded link manifest",
            )
        )
    if "unresolvable_supersedes" in reasons or "invalid_backlink_target" in reasons:
        reason = (
            "unresolvable_supersedes"
            if "unresolvable_supersedes" in reasons
            else "invalid_backlink_target"
        )
        items.append(
            _proposal(
                snapshot_digest,
                "unresolved_link",
                path,
                reason,
                evidence,
                "inspect the target before proposing any link change",
            )
        )
    if "possible_duplicate" in reasons:
        items.append(
            _proposal(
                snapshot_digest,
                "duplicate",
                path,
                "possible_duplicate",
                evidence,
                "compare the candidate notes and request confirmation before consolidation",
            )
        )
    if "confidence_below_threshold" in reasons:
        items.append(
            _proposal(
                snapshot_digest,
                "low_confidence",
                path,
                "confidence_below_threshold",
                evidence,
                "keep the note in review and enrich only after intent is confirmed",
            )
        )


def _link_items(root, snapshot, snapshot_digest, snapshot_result=None, policy_status=None):
    items = []
    seen = set()
    for path in sorted(snapshot.get("notes", {}), key=str.casefold):
        if len(items) >= 5:
            break
        try:
            suggestions = linker.suggest_links(
                root,
                path,
                limit=5,
                snapshot_result=snapshot_result,
                policy_status=policy_status,
            ) if snapshot_result is not None else linker.suggest_links(root, path, limit=5)
        except (OSError, TypeError, ValueError, KeyError):
            continue
        for suggestion in suggestions:
            target = suggestion.get("target")
            if not target or target in seen or len(items) >= 5:
                continue
            seen.add(target)
            evidence = {
                "source": path,
                "target": target,
                "reasons": list(suggestion.get("reasons") or []),
                "score": suggestion.get("score"),
            }
            items.append(
                _proposal(
                    snapshot_digest,
                    "link",
                    target,
                    "link_opportunity",
                    evidence,
                    "review the suggested relationship and accept a link manifest only if useful",
                )
            )
    return items


def build_maintenance_digest(
    vault_root: str,
    today: str,
    limit: int = 10,
    snapshot_result=None,
    policy_status=None,
) -> dict:
    """Build a bounded maintenance queue without mutating the Vault or state."""
    bounded = max(0, min(int(limit), 10))
    snapshot = (
        recall.snapshot_result_to_legacy(vault_root, snapshot_result, policy_status)
        if snapshot_result is not None
        else recall.build_vault_snapshot(vault_root)
    )
    snapshot_digest = snapshot["snapshot_digest"]
    items = []

    try:
        conflicts = freshness.find_conflicts(
            snapshot["root"],
            snapshot_result=snapshot_result,
            policy_status=policy_status,
        ) if snapshot_result is not None else freshness.find_conflicts(snapshot["root"])
    except (OSError, TypeError, ValueError, KeyError):
        conflicts = []
    for conflict in conflicts:
        paths = sorted(set(conflict.get("paths") or []), key=str.casefold)
        if not paths:
            continue
        target = "|".join(paths)
        evidence = {
            "paths": paths,
            "reasons": sorted(set(conflict.get("reasons") or [])),
            "evidence": list(conflict.get("evidence") or []),
        }
        items.append(
            _proposal(
                snapshot_digest,
                "conflict",
                target,
                "conflict_pair",
                evidence,
                "review both notes and accept an explicit supersede/archive manifest only after confirmation",
            )
        )

    policy_status = snapshot.get("policy_status") or {}
    if policy_status.get("errors"):
        evidence = {
            "policy_version": policy_status.get("policy_version"),
            "policy_digest": policy_status.get("policy_digest"),
            "errors": list(policy_status.get("errors") or []),
            "read_only": bool(policy_status.get("read_only")),
        }
        items.append(
            _proposal(
                snapshot_digest,
                "source_policy_drift",
                "policy-source",
                "source_policy_drift",
                evidence,
                "synchronize the governed source documents through the reviewed policy workflow",
            )
        )

    for meta in snapshot.get("notes", {}).values():
        _add_note_items(items, snapshot_digest, meta)

    try:
        index_plan = moc.build_index_plan(
            snapshot["root"],
            snapshot_result=snapshot_result,
            policy_status=policy_status,
        ) if snapshot_result is not None else moc.build_index_plan(snapshot["root"])
    except (OSError, TypeError, ValueError, KeyError):
        index_plan = {}
    if index_plan.get("status") == "proposed" and not snapshot.get("indexes"):
        evidence = {
            "index_path": index_plan.get("index_path"),
            "project_mocs": list(index_plan.get("project_mocs") or []),
            "area_mocs": list(index_plan.get("area_mocs") or []),
        }
        items.append(
            _proposal(
                snapshot_digest,
                "moc_opportunity",
                index_plan.get("index_path", "INDEX.md"),
                "moc_opportunity",
                evidence,
                "review the proposed index/MOC update before accepting a manifest",
            )
        )

    items.extend(
        _link_items(
            snapshot["root"],
            snapshot,
            snapshot_digest,
            snapshot_result=snapshot_result,
            policy_status=policy_status,
        ) if snapshot_result is not None else _link_items(snapshot["root"], snapshot, snapshot_digest)
    )
    items.sort(
        key=lambda item: (
            -item["priority"],
            str(item.get("target", "")).casefold(),
            str(item.get("reason_code", "")).casefold(),
            item["item_id"],
        )
    )
    selected = items[:bounded]
    counts = {}
    for item in selected:
        counts[item["kind"]] = counts.get(item["kind"], 0) + 1
    counts["total"] = len(selected)
    return {
        "today": today,
        "items": selected,
        "counts": counts,
        "policy_status": policy_status,
        "snapshot_digest": snapshot_digest,
        "unapplied_proposals": len(selected),
        "read_only": True,
        "limit": bounded,
    }
