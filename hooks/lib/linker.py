"""Read-only, deterministic link and MOC suggestions."""

import datetime
import hashlib
import os
import re

import recall


STRONG_SCORE = 10.0
MOC_THRESHOLD = 5
WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]*|[\u4e00-\u9fff]{2,}")
STOP_WORDS = {
    "a",
    "an",
    "and",
    "for",
    "from",
    "the",
    "this",
    "that",
    "note",
    "source",
    "the",
    "的",
    "和",
    "笔记",
}
HISTORICAL_MARKERS = ("historical", "history", "archive", "archived", "历史", "归档")


def _safe_relative(path):
    if not isinstance(path, str) or not path.strip():
        raise ValueError("path_traversal")
    normalized = path.replace("\\", "/").strip()
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:/", normalized):
        raise ValueError("path_traversal")
    parts = [part for part in normalized.split("/") if part not in {"", "."}]
    if ".." in parts:
        raise ValueError("path_traversal")
    if not parts:
        raise ValueError("path_traversal")
    return "/".join(parts)


def _without_extension(path):
    return path[:-3] if path.lower().endswith(".md") else path


def _aliases(path):
    normalized = _safe_relative(path)
    without_extension = _without_extension(normalized)
    basename = without_extension.rsplit("/", 1)[-1]
    return {normalized, without_extension, basename, basename + ".md"}


def _alias_map(notes):
    aliases = {}
    for path in notes:
        for alias in _aliases(path):
            aliases.setdefault(alias.casefold(), []).append(path)
    return aliases


def _resolve_link(raw, aliases):
    if not isinstance(raw, str):
        return None
    target = raw.split("|", 1)[0].split("#", 1)[0].strip()
    if not target:
        return None
    if target.startswith("[[") and target.endswith(']]'):
        target = target[2:-2].strip()
    try:
        target = _safe_relative(target)
    except ValueError:
        return None
    matches = aliases.get(target.casefold(), [])
    if len(matches) == 1:
        return matches[0]
    return None


def _resolved_links(meta, aliases):
    values = list(meta.get("wikilinks") or [])
    frontmatter = meta.get("frontmatter") or {}
    for key in ("backlinks", "supersedes", "superseded_by", "new_link", "old_link"):
        values.append(frontmatter.get(key, ""))
    return {resolved for value in values if (resolved := _resolve_link(value, aliases))}


def _terms(meta):
    text = " ".join(
        [
            str(meta.get("title", "")),
            str(meta.get("body", "")),
            " ".join(meta.get("tags") or []),
        ]
    ).lower()
    return {
        term
        for term in WORD_RE.findall(text)
        if term not in STOP_WORDS and len(term) > 1
    }


def _historical_context(meta):
    frontmatter = meta.get("frontmatter") or {}
    explicit = frontmatter.get("historical_context") or frontmatter.get("include_history")
    if str(explicit).strip().lower() in {"1", "true", "yes", "on"}:
        return True
    text = (str(meta.get("title", "")) + " " + str(meta.get("body", ""))).lower()
    return any(marker in text for marker in HISTORICAL_MARKERS)


def _is_archived(meta):
    return meta.get("status") in {"archived", "superseded"} or meta.get("path", "").startswith(
        "40-Archive/"
    )


def _freshness_bonus(meta):
    if _is_archived(meta):
        return -8.0
    if meta.get("status") in {"active", "draft"}:
        return 1.0
    if meta.get("okm") == "dated":
        try:
            until = datetime.date.fromisoformat(meta.get("valid_until", ""))
        except (TypeError, ValueError):
            return -1.0
        return 1.0 if until >= datetime.date.today() else -1.0
    return 0.0


def _operation(source_path, target_path, source_content):
    newline = "\r\n" if "\r\n" in source_content and "\n" not in source_content.replace("\r\n", "") else "\n"
    content = source_content
    if not content.endswith(("\n", "\r")):
        content += newline
    content += "[[" + _without_extension(target_path) + "]]" + newline
    operation_id = "link-" + hashlib.sha256(
        (source_path + "\0" + target_path + "\0" + content).encode("utf-8")
    ).hexdigest()[:24]
    return {
        "operation_id": operation_id,
        "type": "edit",
        "source": source_path,
        "target": source_path,
        "content": content,
    }


def _suggestion(source, target, source_links, target_links, moc_memberships, aliases, source_content):
    score = 0.0
    reasons = []
    if source.get("owner") and source.get("owner") != "unknown" and source.get("owner") == target.get("owner"):
        score += 5.0
        reasons.append("shared owner")
    if source.get("project") and source.get("project") == target.get("project"):
        score += 5.0
        reasons.append("shared project")
    overlap = sorted(_terms(source) & _terms(target), key=str.casefold)
    if overlap:
        score += min(6.0, float(len(overlap) * 2))
        reasons.append("explicit terms:" + ",".join(overlap[:3]))
    shared_mocs = sorted(
        moc_path
        for moc_path, members in moc_memberships.items()
        if source["path"] in members and target["path"] in members
    )
    if shared_mocs:
        score += 4.0
        reasons.append("existing MOC membership")
    if target.get("kind"):
        score += 2.0
        reasons.append("target kind:" + target["kind"])
    reciprocal = source["path"] in target_links
    if reciprocal:
        score += 3.0
        reasons.append("reciprocal link")
    freshness_bonus = _freshness_bonus(target)
    score += freshness_bonus
    if freshness_bonus > 0:
        reasons.append("fresh target")
    elif freshness_bonus < 0 and not _is_archived(target):
        reasons.append("stale target")
    if _is_archived(target):
        reasons.append("historical context")
    return {
        "target": target["path"],
        "score": round(score, 6),
        "reasons": reasons or ["stable path tie-break"],
        "reciprocal": reciprocal,
        "kind": target.get("kind", ""),
        "apply_operation": _operation(source["path"], target["path"], source_content),
    }


def suggest_links(
    vault_root: str,
    note_path: str,
    limit: int = 5,
    snapshot_result=None,
    policy_status=None,
) -> list[dict]:
    """Return advisory link proposals without changing any vault file."""
    requested = _safe_relative(note_path)
    snapshot = (
        recall.snapshot_result_to_legacy(vault_root, snapshot_result, policy_status)
        if snapshot_result is not None
        else recall.build_vault_snapshot(vault_root)
    )
    aliases = _alias_map(snapshot["notes"])
    source_matches = aliases.get(requested.casefold(), [])
    if len(source_matches) != 1:
        raise ValueError("source_not_found:" + requested)
    source_path = source_matches[0]
    source = snapshot["notes"][source_path]
    if source.get("malformed"):
        raise ValueError("malformed_source:" + source_path)
    bounded = max(0, int(limit))
    if bounded == 0:
        return []
    links = {
        path: _resolved_links(meta, aliases)
        for path, meta in snapshot["notes"].items()
    }
    source_links = links[source_path]
    moc_memberships = {
        path: members
        for path, members in links.items()
        if snapshot["notes"][path].get("source_layer") == "moc"
    }
    source_content_path = os.path.join(snapshot["root"], *source_path.split("/"))
    with open(source_content_path, "r", encoding="utf-8") as handle:
        source_content = handle.read()
    candidates = []
    for target_path, target in snapshot["notes"].items():
        if target_path == source_path or target.get("malformed") or target_path in source_links:
            continue
        if _is_archived(target) and not _historical_context(source):
            continue
        candidate = _suggestion(
            source,
            target,
            source_links,
            links[target_path],
            moc_memberships,
            aliases,
            source_content,
        )
        candidate["_strong"] = candidate["score"] >= STRONG_SCORE
        candidates.append(candidate)
    candidates.sort(key=lambda item: (-item["score"], item["target"].casefold()))
    strong = [item for item in candidates if item.pop("_strong")]
    if len(strong) >= MOC_THRESHOLD:
        targets = sorted((item["target"] for item in strong), key=str.casefold)
        return [
            {
                "target": source_path,
                "score": round(sum(item["score"] for item in strong), 6),
                "reasons": ["MOC plan threshold reached", f"strong links:{len(strong)}"],
                "reciprocal": False,
                "kind": "moc",
                "apply_operation": None,
                "moc_plan": {
                    "source": source_path,
                    "targets": targets,
                    "threshold": MOC_THRESHOLD,
                    "operations": [],
                },
            }
        ]
    for item in candidates:
        item.pop("_strong", None)
    return candidates[:bounded]
