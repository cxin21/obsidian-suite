"""Pure central note-governance decisions composed from supplied values only."""

import copy
from datetime import date

import policy as governance_policy
import router
import validator


_BLOCK_ERRORS = {
    "archive_outside_archive_root",
    "plan_outside_allowed_path",
    "project_in_area_path",
    "route_rule_conflict",
    "route_target_unresolved",
    "unknown_owner",
    "path_traversal",
}

_REVIEW_ADVISORIES = {
    "confidence_below_threshold",
    "conflict_pair",
    "evaluation_date_required",
    "possible_duplicate",
    "stale_dated_note",
    "unresolvable_supersedes",
}


def _normalized_identity(value):
    if not isinstance(value, str):
        return ""
    return " ".join(value.split()).casefold()


def _normalized_path(value):
    return value.replace("\\", "/").strip("/").casefold() if isinstance(value, str) else ""


def _duplicate_candidates(path, frontmatter, route_result, existing_notes):
    owner = _normalized_identity(frontmatter.get("owner") or route_result.get("owner"))
    title = _normalized_identity(frontmatter.get("title"))
    kind = _normalized_identity(frontmatter.get("kind"))
    if not owner or owner == "unknown" or not title or not kind:
        return []
    current_path = _normalized_path(path)
    matches = []
    for note in existing_notes or []:
        if not isinstance(note, dict):
            continue
        if _normalized_path(note.get("path")) == current_path:
            continue
        if _normalized_identity(note.get("status")) not in {"active", "draft", "canonical"}:
            continue
        if (
            _normalized_identity(note.get("owner")) == owner
            and _normalized_identity(note.get("title")) == title
            and _normalized_identity(note.get("kind")) == kind
        ):
            matches.append(
                {
                    key: note.get(key)
                    for key in (
                        "path", "title", "owner", "kind", "status", "content_sha256"
                    )
                }
            )
    return sorted(matches, key=lambda item: _normalized_path(item.get("path")))


def _authority(decision, route_result, validation):
    if validation.get("exempt") or route_result.get("status") == "exempt":
        return {"status": "exempt", "canonical": False}
    if decision in {"block", "repair"}:
        return {"status": "needs_repair", "canonical": False}
    if (
        decision == "review"
        or route_result.get("status") != "route"
        or route_result.get("rule_id") is None
    ):
        return {"status": "temporary", "canonical": False}
    return {"status": "canonical_candidate", "canonical": False}


def evaluate_note(path, content, policy, existing_notes=None, as_of=None):
    """Return one deterministic decision without any filesystem access or mutation."""
    route_result = router.route_note(path, content, policy)
    validation = copy.deepcopy(
        validator.validate_note(path, content, policy, as_of=as_of)
    )
    hard_errors = validation["hard_errors"]
    if route_result["status"] in {"conflict", "pending_review"}:
        for reason in route_result["reasons"]:
            if reason in _BLOCK_ERRORS and reason not in hard_errors:
                hard_errors.append(reason)

    frontmatter, _, _ = validator.parse_note(content)
    lifecycle = copy.deepcopy(validation["lifecycle"])
    duplicates = _duplicate_candidates(
        path, frontmatter, route_result, existing_notes
    )
    if duplicates:
        lifecycle["duplicate_candidates"] = duplicates
        if "possible_duplicate" not in lifecycle["advisories"]:
            lifecycle["advisories"].append("possible_duplicate")
        if lifecycle["status"] == "current":
            lifecycle["status"] = "review"
    validation["lifecycle"] = copy.deepcopy(lifecycle)

    if hard_errors:
        decision = (
            "block" if any(error in _BLOCK_ERRORS for error in hard_errors) else "repair"
        )
    elif (
        route_result["status"] == "pending_review"
        or any(item in _REVIEW_ADVISORIES for item in lifecycle["advisories"])
    ):
        decision = "review"
    else:
        decision = "accept"

    reason_codes = list(
        dict.fromkeys(
            list(hard_errors)
            + list(validation.get("warnings") or [])
            + list(lifecycle.get("advisories") or [])
            + list(route_result.get("reasons") or [])
        )
    )
    result = {
        "decision": decision,
        "owner": route_result.get("owner", "unknown"),
        "content_type": frontmatter.get("kind", "unknown"),
        "route": route_result,
        "validation": validation,
        "lifecycle": lifecycle,
        "authority": {},
        "quadrant": route_result["quadrant"],
        "reason_codes": reason_codes,
        "policy_version": policy.get("policy_version"),
        "policy_digest": governance_policy.policy_digest(policy),
        "as_of": as_of.isoformat() if isinstance(as_of, date) else as_of,
    }
    result["authority"] = _authority(decision, route_result, validation)
    return result
