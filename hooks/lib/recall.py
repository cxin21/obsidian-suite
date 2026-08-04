"""Read-only deterministic recall for the governed Obsidian vault."""

import datetime
import hashlib
import json
import os
import re

import governance
import policy as governance_policy
import recall_ranker
import transaction
import validator


READ_BUDGET = 8
RUNTIME_DIRS = {
    ".claudian",
    ".obsidian",
    ".ruff_cache",
    ".runtime",
    ".superpowers",
    "plugin-cache",
}
RECALL_SIGNALS = (
    "之前",
    "上次",
    "相关",
    "回忆",
    "找一下",
    "决策",
    "决定",
    "recall",
    "related",
    "last time",
    "previous",
    "decision",
)
STOP_WORDS = {
    "a",
    "an",
    "and",
    "for",
    "from",
    "the",
    "find",
    "last",
    "time",
    "之前的",
    "上次的",
    "一下",
}
WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]*|[\u4e00-\u9fff]{2,}")
WIKILINK = validator.WIKILINK


def _normalize_relative(path):
    return path.replace("\\", "/").lstrip("./")


def _canonical_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _safe_root(vault_root):
    root = os.path.abspath(os.path.expanduser(vault_root))
    if not os.path.isdir(root) or transaction._is_reparse(root):
        raise ValueError("invalid_vault_root:" + root)
    return root


def _extract_keywords(prompt):
    terms = []
    for raw in WORD_RE.findall((prompt or "").lower()):
        if raw not in STOP_WORDS and raw not in terms:
            terms.append(raw)
    return terms


def _context_value(context, key, prompt, patterns):
    value = context.get(key)
    if isinstance(value, str) and value.strip():
        return value.strip()
    for pattern in patterns:
        match = re.search(pattern, prompt or "", flags=re.IGNORECASE)
        if match:
            return match.group(1).strip()
    return None


def parse_recall_query(prompt: str, context: dict | None = None) -> dict:
    context = dict(context or {})
    text = prompt or ""
    lowered = text.lower()
    intent = "recall" if any(signal in lowered or signal in text for signal in RECALL_SIGNALS) else "general"
    owner = _context_value(context, "owner", text, (r"owner\s*[:=]\s*([\w.-]+)", r"负责人\s*[:：]\s*([\w.-]+)"))
    project = _context_value(context, "project", text, (r"project\s*[:=]\s*([\w./-]+)", r"项目\s*[:：]\s*([\w./-]+)"))
    requested_kind = _context_value(context, "requested_kind", text, (r"kind\s*[:=]\s*([\w-]+)",))
    if not requested_kind:
        if "decision" in lowered or "决定" in text or "决策" in text:
            requested_kind = "decision"
        elif "knowledge" in lowered or "知识" in text:
            requested_kind = "knowledge"
    deadline = context.get("deadline")
    if not deadline:
        deadline_match = re.search(r"(20\d{2}-\d{2}-\d{2})", text)
        deadline = deadline_match.group(1) if deadline_match else None
    complete = all(
        isinstance(context.get(field), str) and context[field].strip()
        for field in ("target", "background", "deliverable", "boundary")
    )
    quadrant = context.get("quadrant") or ("共同已知" if complete else "你的已知、我的未知")
    missing_context = []
    if not owner and not project and not complete:
        missing_context.append("owner")
    if intent == "recall" and not requested_kind and not _extract_keywords(text):
        missing_context.append("intent")
    return {
        "intent": intent,
        "keywords": _extract_keywords(text),
        "owner": owner,
        "project": project,
        "deadline": deadline,
        "requested_kind": requested_kind,
        "quadrant": quadrant,
        "missing_context": sorted(set(missing_context)),
    }


def _source_layer(relative, frontmatter):
    name = os.path.basename(relative).lower()
    if name in {"index.md", "indexes.md"}:
        return "index"
    if relative.startswith("90-MOCs/") or frontmatter.get("kind", "").lower() == "moc" or "moc" in name:
        return "moc"
    return "note"


def _title(relative, frontmatter, body):
    if frontmatter.get("title", "").strip():
        return frontmatter["title"].strip()
    heading = next(
        (line.lstrip("#").strip() for line in body.splitlines() if line.startswith("#")),
        "",
    )
    return heading or os.path.splitext(os.path.basename(relative))[0]


def _note_meta(relative, content):
    frontmatter, body, malformed = validator.parse_note(content)
    normalized = _normalize_relative(relative)
    parts = normalized.split("/")
    project = frontmatter.get("project")
    if not project and normalized.startswith("10-Projects/") and len(parts) > 1:
        project = parts[1]
    links = sorted(set(_normalize_relative(target.strip()) for target in WIKILINK.findall(body)))
    return {
        "path": normalized,
        "title": _title(normalized, frontmatter, body),
        "kind": frontmatter.get("kind", ""),
        "owner": frontmatter.get("owner") or (project if normalized.startswith("10-Projects/") else "unknown"),
        "project": project,
        "status": frontmatter.get("status", ""),
        "okm": frontmatter.get("okm", ""),
        "valid_until": frontmatter.get("valid_until", ""),
        "confidence": frontmatter.get("confidence", ""),
        "tags": sorted(validator._items(frontmatter.get("tags"))),
        "wikilinks": links,
        "source_layer": _source_layer(normalized, frontmatter),
        "malformed": malformed,
        "content_sha256": _sha256(content),
        "body": body,
        "frontmatter": frontmatter,
        "_content": content,
    }


def _load_policy_state(root):
    try:
        policy = governance_policy.load_policy(root)
        status = governance_policy.policy_status(root, policy, require_source_sync=False)
        return policy, status
    except (OSError, TypeError, ValueError, KeyError) as exc:
        return None, {
            "ok": False,
            "policy_version": None,
            "policy_digest": None,
            "errors": ["policy_load_failed:" + str(exc)],
            "warnings": [],
            "read_only": True,
        }


def _annotate_note(meta, policy, policy_status, as_of):
    evaluation = None
    if policy and meta.get("_content") is not None:
        try:
            evaluation = governance.evaluate_note(
                meta["path"], meta["_content"], policy, as_of=as_of
            )
        except (TypeError, ValueError, KeyError):
            evaluation = None
    if evaluation:
        validation = evaluation.get("validation") or {}
        route = evaluation.get("route") or {}
        authority = evaluation.get("authority") or {}
        reasons = list(evaluation.get("reason_codes") or [])
        meta.update(
            {
                "validation_status": (
                    "invalid" if validation.get("hard_errors") else "valid"
                ),
                "route_status": route.get("status", "unknown"),
                "authority_status": authority.get("status", "unknown"),
                "reason_codes": reasons,
            }
        )
    else:
        meta.update(
            {
                "validation_status": "invalid" if meta.get("malformed") else "unknown",
                "route_status": "unknown",
                "authority_status": "unknown",
                "reason_codes": ["governance_evaluation_unavailable"],
            }
        )
    source_errors = list(policy_status.get("errors") or [])
    if source_errors:
        meta["reason_codes"] = sorted(
            set(meta.get("reason_codes") or []) | {"policy_source_drift"}
        )
    meta["policy_version"] = policy_status.get("policy_version")
    meta["policy_digest"] = policy_status.get("policy_digest")
    meta["freshness_status"] = _freshness(meta, as_of)
    meta.pop("_content", None)


def snapshot_result_to_legacy(vault_root, snapshot_result, policy_status=None):
    root = _safe_root(vault_root)
    notes = {
        path: dict(meta)
        for path, meta in (getattr(snapshot_result, "notes", {}) or {}).items()
    }
    supplied_status = policy_status or getattr(snapshot_result, "policy_status", None)
    if supplied_status:
        resolved_status = dict(supplied_status)
    else:
        resolved_status = {
            "ok": getattr(snapshot_result, "status", None) == "complete",
            "policy_version": getattr(snapshot_result, "policy_version", None),
            "policy_digest": getattr(snapshot_result, "policy_digest", None),
            "errors": [],
            "warnings": [],
            "read_only": True,
        }
    policy_state = {
        "policy_version": resolved_status.get("policy_version"),
        "policy_digest": resolved_status.get("policy_digest"),
        "source_status": resolved_status,
    }
    snapshot_digest = getattr(snapshot_result, "snapshot_digest", "") or _sha256(
        _canonical_json(
            {
                "notes": notes,
                "malformed": list(getattr(snapshot_result, "malformed", ()) or ()),
                "policy": policy_state,
            }
        )
    )
    return {
        "root": root,
        "notes": notes,
        "indexes": sorted(set(getattr(snapshot_result, "indexes", ()) or ())),
        "mocs": sorted(set(getattr(snapshot_result, "mocs", ()) or ())),
        "malformed": sorted(set(getattr(snapshot_result, "malformed", ()) or ())),
        "policy": policy_state,
        "policy_status": resolved_status,
        "snapshot_digest": snapshot_digest,
        "snapshot_status": getattr(snapshot_result, "status", "unknown"),
        "files_scanned": int(getattr(snapshot_result, "files_scanned", 0) or 0),
        "bytes_read": int(getattr(snapshot_result, "bytes_read", 0) or 0),
        "elapsed_ms": int(getattr(snapshot_result, "elapsed_ms", 0) or 0),
    }


def build_vault_snapshot(vault_root: str, snapshot_result=None, policy_status=None) -> dict:
    if snapshot_result is not None:
        return snapshot_result_to_legacy(vault_root, snapshot_result, policy_status)
    root = _safe_root(vault_root)
    notes = {}
    malformed = []
    pending = [root]
    while pending:
        directory = pending.pop()
        if transaction._is_reparse(directory):
            continue
        try:
            entries = sorted(os.scandir(directory), key=lambda entry: entry.name.casefold())
        except OSError:
            continue
        for entry in entries:
            if entry.name in RUNTIME_DIRS or entry.name.startswith("."):
                continue
            if transaction._is_reparse(entry.path):
                continue
            if entry.is_dir(follow_symlinks=False):
                pending.append(entry.path)
                continue
            if not entry.name.lower().endswith(".md"):
                continue
            relative = _normalize_relative(os.path.relpath(entry.path, root))
            try:
                with open(entry.path, "r", encoding="utf-8") as handle:
                    content = handle.read()
            except (OSError, UnicodeDecodeError):
                malformed.append(relative)
                continue
            meta = _note_meta(relative, content)
            if meta["malformed"]:
                malformed.append(relative)
            notes[relative] = meta

    policy, policy_status = _load_policy_state(root)
    evaluation_date = datetime.date.today().isoformat()
    for meta in notes.values():
        _annotate_note(meta, policy, policy_status, evaluation_date)
    policy_state = {
        "policy_version": policy_status.get("policy_version"),
        "policy_digest": policy_status.get("policy_digest"),
        "source_status": policy_status,
    }
    digest_material = {
        "notes": {
            path: {
                key: value
                for key, value in meta.items()
                if key not in {"body", "frontmatter"}
            }
            for path, meta in sorted(notes.items())
        },
        "malformed": sorted(malformed),
        "policy": policy_state,
    }
    return {
        "root": root,
        "notes": notes,
        "indexes": sorted(path for path, item in notes.items() if item["source_layer"] == "index"),
        "mocs": sorted(path for path, item in notes.items() if item["source_layer"] == "moc"),
        "malformed": sorted(malformed),
        "policy": policy_state,
        "policy_status": policy_status,
        "snapshot_digest": _sha256(_canonical_json(digest_material)),
    }


def _freshness(meta, as_of=None):
    if meta["status"] == "archived":
        return "archived"
    if meta["okm"] == "dated":
        try:
            until = datetime.date.fromisoformat(meta["valid_until"])
        except (TypeError, ValueError):
            return "invalid"
        try:
            today = datetime.date.fromisoformat(as_of) if as_of else datetime.date.today()
        except (TypeError, ValueError):
            today = datetime.date.today()
        return "stale" if until < today else "current"
    if meta["okm"] == "timeless":
        return "timeless"
    return "unknown"


def _score(meta, query):
    ranked = recall_ranker.rank_candidates([meta], query, limit=1)
    candidate = ranked[0]
    return candidate["score"], candidate["reasons"]


def _evidence_item(meta, query):
    score, reasons = _score(meta, query)
    reason_codes = list(meta.get("reason_codes") or [])
    reason_codes.extend("ranking:" + reason for reason in reasons)
    return {
        "path": meta["path"],
        "title": meta["title"],
        "kind": meta["kind"],
        "owner": meta["owner"],
        "score": score,
        "reason": reasons,
        "reason_codes": sorted(set(reason_codes)),
        "freshness_status": meta.get("freshness_status") or _freshness(meta, query.get("as_of")),
        "source_layer": meta["source_layer"],
        "content_sha256": meta["content_sha256"],
        "validation_status": meta.get("validation_status", "unknown"),
        "route_status": meta.get("route_status", "unknown"),
        "authority_status": meta.get("authority_status", "unknown"),
        "policy_version": meta.get("policy_version"),
        "policy_digest": meta.get("policy_digest"),
    }


def _conflict_evidence(conflict, notes):
    paths = sorted(set(conflict.get("paths") or []), key=str.casefold)
    dates = {}
    for path in paths:
        meta = notes.get(path) or {}
        dates[path] = {
            "created": (meta.get("frontmatter") or {}).get("created", ""),
            "valid_until": meta.get("valid_until", ""),
            "status": meta.get("status", ""),
        }
    return {
        "paths": paths,
        "source": conflict.get("source"),
        "target": conflict.get("target"),
        "reasons": sorted(set(conflict.get("reasons") or [])),
        "evidence": list(conflict.get("evidence") or []),
        "dates": dates,
    }


def recall(
    vault_root: str,
    query: dict,
    limit: int = READ_BUDGET,
    snapshot_result=None,
    policy_status=None,
) -> dict:
    snapshot = build_vault_snapshot(vault_root, snapshot_result, policy_status)
    query = dict(query or {})
    bounded = max(0, min(int(limit), READ_BUDGET))
    all_notes = [
        meta
        for meta in snapshot["notes"].values()
        if not meta["malformed"]
    ]
    as_of = query.get("as_of")
    current_notes = [
        meta
        for meta in all_notes
        if meta.get("status") not in {"archived", "superseded"}
        and meta.get("freshness_status") not in {"stale", "invalid"}
        and meta.get("route_status") == "route"
        and meta.get("authority_status") in {"canonical", "canonical_candidate"}
    ]
    historical_notes = [meta for meta in all_notes if meta not in current_notes]
    ranked = recall_ranker.rank_candidates(current_notes, query, limit=bounded)
    candidates = [_evidence_item(item, query) for item in ranked]
    canonical_count = min(3, bounded)
    canonical = candidates[:canonical_count]
    related = candidates[canonical_count:bounded]
    historical_ranked = recall_ranker.rank_candidates(
        historical_notes, query, limit=bounded
    )
    historical = [_evidence_item(item, query) for item in historical_ranked]
    freshness = [
        _evidence_item(meta, query)
        for meta in sorted(all_notes, key=lambda item: item["path"].casefold())
        if meta.get("freshness_status") in {"stale", "invalid"}
    ]
    try:
        import freshness as freshness_module

        raw_conflicts = freshness_module.find_conflicts(snapshot["root"])
        conflicts = [
            _conflict_evidence(item, snapshot["notes"])
            for item in raw_conflicts
        ]
    except (OSError, TypeError, ValueError, KeyError):
        conflicts = []
    gaps = list(query.get("missing_context", []))
    snapshot_status = snapshot.get("snapshot_status")
    if snapshot_status in {"partial", "stale", "failed"}:
        gaps.append("snapshot_" + snapshot_status)
    if not candidates:
        gaps.append("canonical")
    if snapshot["policy_status"].get("errors"):
        gaps.append("policy_source_drift")
    if query.get("owner") and not any(
        meta.get("owner") == query["owner"] for meta in all_notes
    ):
        gaps.append("unknown_owner")
    return {
        "canonical": canonical,
        "related": related,
        "historical": historical,
        "freshness": freshness,
        "conflicts": sorted(
            conflicts,
            key=lambda item: tuple(path.casefold() for path in item.get("paths", [])),
        ),
        "gaps": sorted(set(gaps)),
        "query": query,
        "snapshot_digest": snapshot["snapshot_digest"],
        "policy_status": snapshot["policy_status"],
        "discovery": {
            "index_paths": list(snapshot["indexes"]),
            "moc_paths": list(snapshot["mocs"]),
            "paths_considered": sorted(
                set(snapshot["indexes"]) | set(snapshot["mocs"]),
                key=str.casefold,
            ),
        },
        "read_budget": bounded,
    }
