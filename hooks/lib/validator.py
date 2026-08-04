"""Pure governance validation for Obsidian note content."""
from datetime import date
import re


KNOWLEDGE_ROOTS = ("10-Projects/", "20-Areas/", "30-Resources/")
PLAN_PATHS = ("40-Archive/plans/", ".superpowers/")
WIKILINK = re.compile(r"\[\[([^\]]+)\]\]")


def parse_note(content):
    """Return ``(frontmatter, body, malformed)`` without touching the filesystem."""
    normalized = (content or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    if not lines or lines[0].strip() != "---":
        return {}, normalized, True
    closing = next((index for index, line in enumerate(lines[1:], 1) if line.strip() == "---"), None)
    if closing is None:
        return {}, normalized, True
    frontmatter = {}
    for line in lines[1:closing]:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or ":" not in stripped:
            continue
        key, _, value = stripped.partition(":")
        frontmatter[key.strip().lower()] = value.strip().strip("\"'")
    return frontmatter, "\n".join(lines[closing + 1:]), False


def _items(value):
    if not value:
        return []
    value = value.strip()
    if value.startswith("[") and value.endswith("]"):
        return [item.strip().strip("\"'") for item in value[1:-1].split(",") if item.strip()]
    return [value]


def _valid_date(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return False
    try:
        date.fromisoformat(value)
        return True
    except (TypeError, ValueError):
        return False


def _safe_path(path):
    normalized = (path or "").replace("\\", "/")
    return normalized and not normalized.startswith("/") and not re.match(r"^[A-Za-z]:/", normalized) and ".." not in normalized.split("/")


def _valid_wikilink(value):
    match = WIKILINK.fullmatch((value or "").strip())
    return bool(match and match.group(1).strip())


def _exception(path, policy):
    return any(path == item or path.startswith(item.rstrip("/") + "/") for item in policy["exceptions"]["paths"])


def _lifecycle(status="current", advisories=None):
    return {
        "status": status,
        "advisories": list(dict.fromkeys(advisories or [])),
        "readable": True,
        "recallable": True,
        "automatic_refresh": False,
        "duplicate_candidates": [],
    }


def _report(errors=None, warnings=None, exempt=False, lifecycle=None):
    return {
        "hard_errors": list(errors or []),
        "warnings": list(warnings or []),
        "exempt": bool(exempt),
        "lifecycle": lifecycle or _lifecycle("exempt" if exempt else "current"),
    }


def freshness_result(path, content, policy):
    """Return only the legacy guard freshness errors for adapter compatibility."""
    path = (path or "").replace("\\", "/")
    fm, _, malformed = parse_note(content)
    if malformed or not fm.get("okm", "").strip():
        return ["missing_required:okm"]
    is_knowledge = any(root in path for root in KNOWLEDGE_ROOTS)
    kind = fm.get("kind", "").strip()
    if is_knowledge and not kind:
        return ["missing_required:kind"]
    if is_knowledge and fm.get("okm", "").lower() == "dated" and not fm.get("valid_until", "").strip():
        return ["missing_valid_until"]
    if is_knowledge and kind not in policy["frontmatter"]["kind"]:
        return ["invalid_kind"]
    if is_knowledge and kind in ("change", "evidence", "log"):
        return ["operational_kind_outside_exception"]
    if kind == "plan" and not any(marker in path for marker in PLAN_PATHS):
        return ["plan_outside_allowed_path"]
    return []


def validate_note(path, content, policy, as_of=None):
    """Validate a note using only supplied values; returns a stable report dict."""
    normalized_path = (path or "").replace("\\", "/")
    errors, warnings, advisories = [], [], []
    evaluation_date = None
    if as_of is not None:
        if isinstance(as_of, date):
            evaluation_date = as_of
        elif _valid_date(as_of):
            evaluation_date = date.fromisoformat(as_of)
        else:
            errors.append("invalid_evaluation_date")
    if not _safe_path(path):
        return _report(["path_traversal"], warnings, lifecycle=_lifecycle("invalid"))
    if _exception(normalized_path, policy):
        return _report(errors, warnings, exempt=True)
    fm, body, malformed = parse_note(content)
    if malformed:
        return _report(["malformed_frontmatter"], warnings, lifecycle=_lifecycle("invalid"))
    required = policy["frontmatter"]["required"]
    for field in required:
        if not fm.get(field, "").strip():
            errors.append("missing_required:" + field)
    if fm.get("okm") and fm["okm"].lower() not in policy["frontmatter"]["okm"]:
        errors.append("invalid_okm")
    if fm.get("status") and fm["status"].lower() not in policy["frontmatter"]["status"]:
        errors.append("invalid_status")
    kind = fm.get("kind", "").lower()
    operational = policy["exceptions"]["operational_kinds"]
    if kind and kind not in policy["frontmatter"]["kind"] and kind not in operational:
        errors.append("invalid_kind")
    if "archive_class" in fm and fm["archive_class"] not in policy["frontmatter"]["archive_class"]:
        errors.append("invalid_archive_class")
    if kind in operational and not _exception(normalized_path, policy):
        errors.append("operational_kind_outside_exception")
    if len(fm.get("title", "")) > policy["frontmatter"]["title_max_chars"]:
        errors.append("title_too_long")
    tags = _items(fm.get("tags"))
    if fm.get("tags") and len(tags) < policy["frontmatter"]["tags_min"]:
        errors.append("tags_too_few")
    if len(tags) > policy["frontmatter"]["tags_max"]:
        errors.append("tags_too_many")
    if fm.get("created") and not _valid_date(fm["created"]):
        errors.append("invalid_created")
    if (fm.get("okm", "").lower() == "dated"
            and policy["freshness"]["requires_valid_until"]):
        valid_until = fm.get("valid_until", "")
        if not valid_until:
            errors.append("missing_valid_until")
        elif not _valid_date(valid_until):
            errors.append("invalid_valid_until")
        elif evaluation_date is None:
            advisories.append("evaluation_date_required")
        elif date.fromisoformat(valid_until) < evaluation_date:
            advisories.append("stale_dated_note")
    if fm.get("okm", "").lower() == "pointer" and not WIKILINK.search(body):
        errors.append("pointer_missing_wikilink")
    if kind == "plan" and not any(marker in normalized_path for marker in PLAN_PATHS):
        errors.append("plan_outside_allowed_path")
    if fm.get("status", "").lower() == policy["supersession"]["archived_status"] and not normalized_path.startswith(policy["routing"]["archive"] + "/"):
        errors.append("archive_outside_archive_root")
    route = fm.get("route", "").lower()
    if route == "project" and normalized_path.startswith("20-Areas/"):
        errors.append("project_in_area_path")
    confidence = fm.get("confidence")
    if confidence:
        try:
            if float(confidence) < policy["routing"]["confidence_threshold"]:
                advisories.append("confidence_below_threshold")
        except ValueError:
            errors.append("invalid_confidence")
    if normalized_path.startswith("10-Projects/") and fm.get("owner"):
        owner = normalized_path.split("/")[1] if len(normalized_path.split("/")) > 1 else ""
        if fm["owner"] != owner:
            errors.append("unknown_owner")
    for field in (policy["supersession"]["new_link_field"], policy["supersession"]["old_link_field"]):
        if field in fm:
            if not fm[field].strip():
                errors.append("missing_" + field + "_link")
            elif not _valid_wikilink(fm[field]):
                errors.append("invalid_" + field + "_link")
    links = WIKILINK.findall(body + "\n" + fm.get("supersedes", "") + "\n" + fm.get("superseded_by", "") + "\n" + fm.get("backlinks", ""))
    if "[[Missing Note]]" in body:
        advisories.append("orphan_link")
    if _valid_wikilink(fm.get("supersedes")) and any(link.startswith("Missing") for link in links):
        advisories.append("unresolvable_supersedes")
    if fm.get("conflicts_with"):
        advisories.append("conflict_pair")
    if fm.get("backlinks") and any(link.startswith("Missing") for link in links):
        advisories.append("invalid_backlink_target")
    if fm.get("moc_candidate", "").strip().lower() in {"1", "true", "yes"}:
        advisories.append("moc_opportunity")
    lifecycle_status = "current"
    if "conflict_pair" in advisories:
        lifecycle_status = "conflicted"
    elif "stale_dated_note" in advisories:
        lifecycle_status = "stale"
    elif advisories:
        lifecycle_status = "review"
    return _report(
        errors,
        warnings,
        lifecycle=_lifecycle(lifecycle_status, advisories),
    )
