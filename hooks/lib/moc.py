"""Read-only MOC and vault index plan builders."""

import hashlib
import os
import re

import freshness
import linker
import policy as governance_policy
import recall


MOC_ROOT = "90-MOCs"
INDEX_PATH = "90-MOCs/INDEX.md"
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _safe_owner(owner):
    if not isinstance(owner, str) or not owner.strip():
        raise ValueError("owner_required")
    value = owner.strip()
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip("-")
    if not safe:
        raise ValueError("invalid_owner")
    return safe


def _canonical_notes(snapshot, owner):
    return [
        meta
        for meta in snapshot["notes"].values()
        if not meta.get("malformed")
        and meta.get("owner") == owner
        and meta.get("status") in {"active", "draft"}
    ]


def _created_date(notes):
    dates = [
        meta.get("frontmatter", {}).get("created", "")
        for meta in notes
        if DATE_RE.fullmatch(meta.get("frontmatter", {}).get("created", ""))
    ]
    return max(dates) if dates else "1970-01-01"


def _link_name(path):
    return linker._without_extension(path)


def _raw_links(meta):
    values = list(meta.get("wikilinks") or [])
    for key in ("backlinks", "supersedes", "superseded_by"):
        value = (meta.get("frontmatter") or {}).get(key, "")
        if value:
            values.append(value)
    return values


def _raw_target(raw):
    if not isinstance(raw, str):
        return ""
    value = raw.split("|", 1)[0].split("#", 1)[0].strip()
    if value.startswith("[[") and value.endswith(']]'):
        value = value[2:-2].strip()
    return value.replace("\\", "/").lstrip("./")


def _has_link(meta, target_path):
    target = _link_name(target_path).casefold()
    return any(_link_name(_raw_target(raw)).casefold() == target for raw in _raw_links(meta))


def _append_link(content, target_path):
    newline = "\r\n" if "\r\n" in content and "\n" not in content.replace("\r\n", "") else "\n"
    if not content.endswith(("\n", "\r")):
        content += newline
    return content + "[[" + _link_name(target_path) + "]]" + newline


def _operation(operation_id_prefix, source, target, kind, content):
    operation_id = operation_id_prefix + hashlib.sha256(
        (str(source) + "\0" + target + "\0" + content).encode("utf-8")
    ).hexdigest()[:24]
    return {
        "operation_id": operation_id,
        "type": kind,
        "source": source,
        "target": target,
        "content": content,
    }


def _moc_body(owner, notes):
    title = (owner + " MOC")[:20]
    lines = [
        "---",
        "okm: timeless",
        "title: " + title,
        "created: " + _created_date(notes),
        "tags: [moc, " + owner + ", index]",
        "status: active",
        "kind: knowledge",
        "owner: " + owner,
        "---",
        "# " + title,
    ]
    groups = {}
    for meta in sorted(notes, key=lambda item: item["path"].casefold()):
        groups.setdefault(meta.get("project") or "unassigned", []).append(meta)
    for project in sorted(groups, key=str.casefold):
        lines.append("## Project: " + project)
        for meta in groups[project]:
            lines.append("- [[" + _link_name(meta["path"]) + "]] " + meta["title"])
    return "\n".join(lines) + "\n", groups


def build_moc_plan(vault_root: str, owner: str, threshold: int = 5) -> dict:
    """Build a data-only MOC proposal for one owner."""
    safe_owner = _safe_owner(owner)
    try:
        threshold = int(threshold)
    except (TypeError, ValueError) as exc:
        raise ValueError("invalid_threshold") from exc
    if threshold < 1:
        raise ValueError("invalid_threshold")
    snapshot = recall.build_vault_snapshot(vault_root)
    policy = governance_policy.load_policy(snapshot["root"])
    policy_digest = governance_policy.policy_digest(policy)
    notes = _canonical_notes(snapshot, owner)
    moc_path = MOC_ROOT + "/" + safe_owner + ".md"
    base = {
        "owner": owner,
        "threshold": threshold,
        "canonical_count": len(notes),
        "moc_path": moc_path,
        "snapshot_digest": snapshot["snapshot_digest"],
        "policy_digest": policy_digest,
        "read_only": True,
    }
    if len(notes) < threshold:
        return {
            **base,
            "status": "noop",
            "reason": "below_threshold",
            "notes": [],
            "groups": {},
            "body": "",
            "operations": [],
        }
    body, groups = _moc_body(owner, notes)
    operations = []
    existing_moc = snapshot["notes"].get(moc_path)
    if existing_moc:
        operations.append(_operation("moc-edit-", moc_path, moc_path, "edit", body))
    else:
        operations.append(_operation("moc-create-", None, moc_path, "create", body))
    for meta in notes:
        if _has_link(meta, moc_path):
            continue
        note_abs = os.path.join(snapshot["root"], *meta["path"].split("/"))
        with open(note_abs, "r", encoding="utf-8") as handle:
            content = handle.read()
        operations.append(
            _operation(
                "moc-backlink-",
                meta["path"],
                meta["path"],
                "edit",
                _append_link(content, moc_path),
            )
        )
    operations.sort(key=lambda operation: operation["operation_id"])
    return {
        **base,
        "status": "proposed",
        "reason": "threshold_reached",
        "notes": [meta["path"] for meta in sorted(notes, key=lambda item: item["path"].casefold())],
        "groups": {
            project: [meta["path"] for meta in sorted(items, key=lambda item: item["path"].casefold())]
            for project, items in sorted(groups.items(), key=lambda item: item[0].casefold())
        },
        "body": body,
        "operations": operations,
    }


def _incoming_and_unresolved(snapshot):
    aliases = linker._alias_map(snapshot["notes"])
    incoming = {path: set() for path in snapshot["notes"]}
    unresolved = 0
    for source, meta in snapshot["notes"].items():
        for raw in _raw_links(meta):
            target = linker._resolve_link(raw, aliases)
            if target:
                incoming[target].add(source)
            elif _raw_target(raw):
                unresolved += 1
    return incoming, unresolved


def _index_body(project_mocs, area_mocs, policy, stale_count, orphan_count, unresolved_conflicts, unresolved_links):
    lines = [
        "---",
        "okm: timeless",
        "title: Vault Index",
        "created: 1970-01-01",
        "tags: [index, vault, navigation]",
        "status: active",
        "kind: knowledge",
        "---",
        "# Vault Index",
        "",
        "## Project MOCs",
    ]
    lines.extend("- [[" + _link_name(path) + "]]" for path in project_mocs)
    lines.extend(["", "## Area MOCs"])
    lines.extend("- [[" + _link_name(path) + "]]" for path in area_mocs)
    lines.extend(
        [
            "",
            "## Maintenance",
            "- policy_version: " + str(policy["version"]),
            "- policy_digest: " + policy["digest"],
            "- stale_count: " + str(stale_count),
            "- orphan_count: " + str(orphan_count),
            "- unresolved_conflicts: " + str(unresolved_conflicts),
            "- unresolved_wikilinks: " + str(unresolved_links),
            "",
        ]
    )
    return "\n".join(lines)


def build_index_plan(vault_root: str, snapshot_result=None, policy_status=None) -> dict:
    """Build a deterministic vault index proposal without applying it."""
    snapshot = (
        recall.snapshot_result_to_legacy(vault_root, snapshot_result, policy_status)
        if snapshot_result is not None
        else recall.build_vault_snapshot(vault_root)
    )
    policy = governance_policy.load_policy(snapshot["root"])
    policy_digest = governance_policy.policy_digest(policy)
    aliases = linker._alias_map(snapshot["notes"])
    project_mocs = []
    area_mocs = []
    for path, meta in snapshot["notes"].items():
        if meta.get("source_layer") != "moc":
            continue
        raw_targets = [_raw_target(raw) for raw in _raw_links(meta)]
        if any(target.startswith("10-Projects/") for target in raw_targets):
            project_mocs.append(path)
        if any(target.startswith("20-Areas/") for target in raw_targets):
            area_mocs.append(path)
    project_mocs = sorted(set(project_mocs), key=str.casefold)
    area_mocs = sorted(set(area_mocs), key=str.casefold)
    incoming, unresolved_links = _incoming_and_unresolved(snapshot)
    orphan_paths = []
    for path, meta in snapshot["notes"].items():
        if (
            not meta.get("malformed")
            and meta.get("source_layer") == "note"
            and meta.get("status") in {"active", "draft"}
            and not incoming[path]
        ):
            orphan_paths.append(path)
    freshness_report = freshness.scan_freshness(
        snapshot["root"],
        _created_date(list(snapshot["notes"].values())),
        snapshot_result=snapshot_result,
        policy_status=policy_status,
    )
    conflicts = freshness.find_conflicts(
        snapshot["root"],
        snapshot_result=snapshot_result,
        policy_status=policy_status,
    )
    policy_info = {"version": policy["policy_version"], "digest": policy_digest, "status": "valid"}
    body = _index_body(
        project_mocs,
        area_mocs,
        policy_info,
        freshness_report["counts"]["stale"],
        len(orphan_paths),
        len(conflicts),
        unresolved_links,
    )
    existing = snapshot["notes"].get(INDEX_PATH)
    if existing:
        operations = [_operation("index-edit-", INDEX_PATH, INDEX_PATH, "edit", body)]
    else:
        operations = [_operation("index-create-", None, INDEX_PATH, "create", body)]
    return {
        "status": "proposed",
        "index_path": INDEX_PATH,
        "body": body,
        "operations": operations,
        "project_mocs": project_mocs,
        "area_mocs": area_mocs,
        "policy": policy_info,
        "policy_digest": policy_digest,
        "stale_count": freshness_report["counts"]["stale"],
        "orphan_count": len(orphan_paths),
        "orphan_paths": sorted(orphan_paths, key=str.casefold),
        "unresolved_conflicts": len(conflicts),
        "unresolved_wikilinks": unresolved_links,
        "snapshot_digest": snapshot["snapshot_digest"],
        "read_only": True,
    }
