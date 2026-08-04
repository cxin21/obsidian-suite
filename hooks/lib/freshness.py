"""Deterministic freshness, conflict, and supersession planning."""

import datetime
import hashlib
import os
import re

import linker
import policy as governance_policy
import recall
import validator


STATUSES = ("current", "review", "urgent", "stale", "timeless", "invalid", "exempt")


def _today(value):
    try:
        return datetime.date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("invalid_today:" + str(value)) from exc


def _windows(windows):
    if not isinstance(windows, (tuple, list)) or len(windows) != 3:
        raise ValueError("invalid_freshness_windows")
    values = tuple(int(value) for value in windows)
    if not values[0] > values[1] > values[2] >= 0:
        raise ValueError("invalid_freshness_windows")
    return values


def _is_exception(path, policy):
    return any(
        path == item or path.startswith(item.rstrip("/") + "/")
        for item in policy["exceptions"]["paths"]
    )


def _review_marked(meta):
    frontmatter = meta.get("frontmatter") or {}
    for key in ("review", "needs_review", "review_status", "freshness"):
        value = str(frontmatter.get(key, "")).strip().lower()
        if value in {"1", "true", "yes", "on", "required", "review", "urgent"}:
            return value
    return ""


def _freshness_item(meta, today, windows, policy):
    path = meta["path"]
    if meta.get("malformed"):
        return "invalid", None, "malformed frontmatter"
    if _is_exception(path, policy) or meta.get("status") in {"archived", "superseded"}:
        reason = "policy exemption" if _is_exception(path, policy) else "archived or superseded"
        return "exempt", None, reason
    dated_kinds = set(policy["freshness"]["dated_kinds"])
    is_dated = meta.get("okm") == "dated" and meta.get("kind") in dated_kinds
    if is_dated:
        valid_until = meta.get("valid_until", "")
        try:
            deadline = datetime.date.fromisoformat(valid_until)
        except (TypeError, ValueError):
            return "invalid", None, "invalid valid_until"
        remaining = (deadline - today).days
        if remaining <= windows[2]:
            status = "stale"
        elif remaining <= windows[1]:
            status = "urgent"
        elif remaining <= windows[0]:
            status = "review"
        else:
            status = "current"
        return status, remaining, "valid_until window"
    marker = _review_marked(meta)
    if marker:
        return ("urgent" if marker == "urgent" else "review"), None, "explicit review marker"
    return "timeless", None, "timeless or undated knowledge"


def scan_freshness(
    vault_root: str,
    today: str,
    windows: tuple[int, int, int] = (30, 14, 3),
    snapshot_result=None,
    policy_status=None,
) -> dict:
    """Scan note freshness without writing to the vault."""
    current_day = _today(today)
    freshness_windows = _windows(windows)
    snapshot = (
        recall.snapshot_result_to_legacy(vault_root, snapshot_result, policy_status)
        if snapshot_result is not None
        else recall.build_vault_snapshot(vault_root)
    )
    policy = governance_policy.load_policy(snapshot["root"])
    items = []
    counts = {status: 0 for status in STATUSES}
    for path, meta in sorted(snapshot["notes"].items(), key=lambda item: item[0].casefold()):
        status, remaining, reason = _freshness_item(meta, current_day, freshness_windows, policy)
        counts[status] += 1
        items.append(
            {
                "path": path,
                "title": meta["title"],
                "kind": meta["kind"],
                "owner": meta["owner"],
                "status": status,
                "valid_until": meta["valid_until"],
                "days_remaining": remaining,
                "reason": reason,
            }
        )
    return {
        "today": today,
        "windows": list(freshness_windows),
        "items": items,
        "counts": counts,
        "snapshot_digest": snapshot["snapshot_digest"],
        "read_only": True,
    }


def _pair_key(left, right):
    return tuple(sorted((left, right), key=str.casefold))


def _add_conflict(conflicts, left, right, reason, evidence):
    if not left or not right or left == right:
        return
    key = _pair_key(left, right)
    item = conflicts.setdefault(
        key,
        {
            "paths": list(key),
            "source": left,
            "target": right,
            "reasons": [],
            "evidence": [],
        },
    )
    if reason not in item["reasons"]:
        item["reasons"].append(reason)
    item["evidence"].append(evidence)


def _field_target(meta, field, aliases):
    return linker._resolve_link((meta.get("frontmatter") or {}).get(field, ""), aliases)


def find_conflicts(vault_root: str, snapshot_result=None, policy_status=None) -> list[dict]:
    """Return deterministic conflict pairs with source evidence."""
    snapshot = (
        recall.snapshot_result_to_legacy(vault_root, snapshot_result, policy_status)
        if snapshot_result is not None
        else recall.build_vault_snapshot(vault_root)
    )
    notes = snapshot["notes"]
    aliases = linker._alias_map(notes)
    conflicts = {}
    policy = governance_policy.load_policy(snapshot["root"])
    archived_status = policy["supersession"]["archived_status"]
    for path, meta in notes.items():
        frontmatter = meta.get("frontmatter") or {}
        explicit = linker._resolve_link(frontmatter.get("conflicts_with", ""), aliases)
        if explicit:
            _add_conflict(
                conflicts,
                path,
                explicit,
                "explicit conflicts_with",
                {"path": path, "field": "conflicts_with", "target": explicit},
            )
        supersedes = _field_target(meta, "supersedes", aliases)
        if supersedes:
            counterpart = notes[supersedes]
            if _field_target(counterpart, "superseded_by", aliases) != path:
                _add_conflict(
                    conflicts,
                    path,
                    supersedes,
                    "contradictory supersedes relation",
                    {"path": path, "field": "supersedes", "target": supersedes},
                )
            if counterpart.get("status") != archived_status:
                _add_conflict(
                    conflicts,
                    path,
                    supersedes,
                    "contradictory status",
                    {"path": supersedes, "field": "status", "value": counterpart.get("status", "")},
                )
        superseded_by = _field_target(meta, "superseded_by", aliases)
        if superseded_by:
            counterpart = notes[superseded_by]
            if _field_target(counterpart, "supersedes", aliases) != path:
                _add_conflict(
                    conflicts,
                    path,
                    superseded_by,
                    "contradictory supersedes relation",
                    {"path": path, "field": "superseded_by", "target": superseded_by},
                )
    title_groups = {}
    for path, meta in notes.items():
        title = str(meta.get("title", "")).strip().casefold()
        if title:
            title_groups.setdefault(title, []).append((path, meta))
    for group in title_groups.values():
        group.sort(key=lambda item: item[0].casefold())
        for index, (left_path, left) in enumerate(group):
            for right_path, right in group[index + 1 :]:
                left_status = left.get("status")
                right_status = right.get("status")
                if left_status != right_status and {left_status, right_status} <= {"active", "draft", "archived"}:
                    _add_conflict(
                        conflicts,
                        left_path,
                        right_path,
                        "contradictory status",
                        {"paths": [left_path, right_path], "field": "status"},
                    )
                if (
                    left.get("okm") == right.get("okm") == "dated"
                    and left.get("valid_until")
                    and right.get("valid_until")
                    and left.get("valid_until") != right.get("valid_until")
                ):
                    _add_conflict(
                        conflicts,
                        left_path,
                        right_path,
                        "contradictory valid_until",
                        {"paths": [left_path, right_path], "field": "valid_until"},
                    )
    result = []
    for key in sorted(conflicts, key=lambda value: tuple(part.casefold() for part in value)):
        item = conflicts[key]
        item["reasons"] = sorted(set(item["reasons"]))
        item["evidence"] = sorted(
            item["evidence"], key=lambda value: repr(sorted(value.items()))
        )
        result.append(item)
    return result


def _metadata_content(content, field, link, aliases):
    frontmatter, _, malformed = validator.parse_note(content)
    if malformed:
        raise ValueError("malformed_source")
    raw_existing = frontmatter.get(field, "")
    existing = linker._resolve_link(raw_existing, aliases)
    if raw_existing and existing:
        if existing == link:
            return content, False
        raise ValueError("conflicting_" + field)
    if raw_existing:
        raise ValueError("conflicting_" + field)
    lines = content.splitlines(keepends=True)
    closing = next((index for index, line in enumerate(lines[1:], 1) if line.strip() == "---"), None)
    if closing is None:
        raise ValueError("malformed_frontmatter")
    newline = "\r\n" if any("\r\n" in line for line in lines) else "\n"
    lines.insert(closing, f"{field}: [[{linker._without_extension(link)}]]{newline}")
    return "".join(lines), True


def _edit_operation(source, target, field, content):
    operation_id = "supersede-" + hashlib.sha256(
        (source + "\0" + target + "\0" + field + "\0" + content).encode("utf-8")
    ).hexdigest()[:24]
    return {
        "operation_id": operation_id,
        "type": "edit",
        "source": source,
        "target": source,
        "content": content,
    }


def build_supersedes_plan(vault_root: str, source: str, target: str) -> dict:
    """Propose reciprocal supersession metadata without changing either note."""
    source_requested = linker._safe_relative(source)
    target_requested = linker._safe_relative(target)
    snapshot = recall.build_vault_snapshot(vault_root)
    aliases = linker._alias_map(snapshot["notes"])
    source_matches = aliases.get(source_requested.casefold(), [])
    target_matches = aliases.get(target_requested.casefold(), [])
    if len(source_matches) != 1:
        raise ValueError("source_not_found:" + source_requested)
    if len(target_matches) != 1:
        raise ValueError("target_not_found:" + target_requested)
    source_path, target_path = source_matches[0], target_matches[0]
    if source_path == target_path:
        raise ValueError("supersedes_self_link")
    source_abs = os.path.join(snapshot["root"], *source_path.split("/"))
    target_abs = os.path.join(snapshot["root"], *target_path.split("/"))
    with open(source_abs, "r", encoding="utf-8") as handle:
        source_content = handle.read()
    with open(target_abs, "r", encoding="utf-8") as handle:
        target_content = handle.read()
    source_before = (snapshot["notes"][source_path].get("frontmatter") or {}).get(
        "supersedes", "absent"
    )
    target_before = (snapshot["notes"][target_path].get("frontmatter") or {}).get(
        "superseded_by", "absent"
    )
    source_next, source_changed = _metadata_content(
        source_content, "supersedes", target_path, aliases
    )
    target_next, target_changed = _metadata_content(
        target_content, "superseded_by", source_path, aliases
    )
    operations = []
    if source_changed:
        operations.append(_edit_operation(source_path, target_path, "supersedes", source_next))
    if target_changed:
        operations.append(_edit_operation(target_path, source_path, "superseded_by", target_next))
    operations.sort(key=lambda operation: operation["operation_id"])
    return {
        "source": source_path,
        "target": target_path,
        "reversible": True,
        "snapshot_digest": snapshot["snapshot_digest"],
        "operations": operations,
        "rollback": [
            {"path": source_path, "field": "supersedes", "value": source_before},
            {"path": target_path, "field": "superseded_by", "value": target_before},
        ],
        "read_only": True,
    }
