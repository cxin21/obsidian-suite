"""Pure, recommendation-only note routing."""

from context import normalize_quadrant
from validator import parse_note


def _is_exception(path, policy):
    return any(
        path == item or path.startswith(item.rstrip("/") + "/")
        for item in policy["exceptions"]["paths"]
    )


def _precedence(rule):
    value = rule.get("precedence")
    return value if isinstance(value, int) and not isinstance(value, bool) else 2**31


def _selector_match(path, rule):
    """Return selector bindings for one matching rule, otherwise ``None``."""
    prefix = rule.get("path_prefix")
    if isinstance(prefix, str):
        normalized_prefix = prefix.replace("\\", "/").rstrip("/") + "/"
        if path.startswith(normalized_prefix):
            return {}
        return None

    selector = rule.get("selector")
    if not isinstance(selector, str) or not selector.endswith("/"):
        return None
    selector_parts = selector.rstrip("/").split("/")
    path_parts = path.split("/")
    if len(path_parts) <= len(selector_parts):
        return None
    bindings = {}
    for expected, actual in zip(selector_parts, path_parts):
        if expected.startswith("{") and expected.endswith("}"):
            name = expected[1:-1]
            if not name or not actual or actual in {".", ".."}:
                return None
            bindings[name] = actual
        elif expected != actual:
            return None
    return bindings


def _matched_rules(path, policy):
    matches = []
    for rule in policy.get("routing", {}).get("rules", []):
        if not isinstance(rule, dict):
            continue
        bindings = _selector_match(path, rule)
        if bindings is not None:
            matches.append((rule, bindings))
    return sorted(
        matches,
        key=lambda item: (_precedence(item[0]), str(item[0].get("id", ""))),
    )


def _target_directory(rule, bindings, owner, path):
    template = rule.get("target_template") or rule.get("target")
    if not isinstance(template, str):
        return None
    filename = path.rsplit("/", 1)[-1]
    slug = filename[:-3] if filename.lower().endswith(".md") else filename
    values = dict(bindings)
    values.update({"owner": owner, "slug": slug})
    try:
        target = template.format(**values).replace("\\", "/").rstrip("/")
    except (KeyError, ValueError):
        return None
    if target.lower().endswith(".md"):
        target = target.rsplit("/", 1)[0] if "/" in target else ""
    return target or None


def _result(status, target, owner, confidence, reasons, quadrant, rule_id, matched):
    return {
        "status": status,
        "target": target,
        "owner": owner,
        "confidence": confidence,
        "reasons": reasons,
        "quadrant": normalize_quadrant(quadrant),
        "rule_id": rule_id,
        "matched_rules": [str(rule.get("id", "")) for rule, _ in matched],
    }


def route_note(path, content, policy):
    """Recommend a PARA target without reading, writing, or moving files."""
    normalized = (path or "").replace("\\", "/")
    fm, _, _ = parse_note(content)
    threshold = policy["routing"]["confidence_threshold"]
    try:
        confidence = float(fm.get("confidence", "0.93"))
    except (TypeError, ValueError):
        confidence = 0.0

    parts = normalized.split("/")
    path_owner = parts[1] if normalized.startswith("10-Projects/") and len(parts) > 2 else ""
    owner = fm.get("owner") or path_owner or "unknown"
    matched = _matched_rules(normalized, policy)
    best_precedence = _precedence(matched[0][0]) if matched else None
    best = [
        item for item in matched if _precedence(item[0]) == best_precedence
    ]

    if _is_exception(normalized, policy):
        selected = best[0] if len(best) == 1 else None
        rule_id = (
            str(selected[0].get("id"))
            if selected and selected[0].get("id") is not None
            else None
        )
        return _result(
            "exempt", None, owner, confidence, ["policy exception path"],
            "共同已知", rule_id, matched,
        )

    if len(best) > 1:
        return _result(
            "conflict",
            None,
            owner,
            confidence,
            ["route_rule_conflict"],
            "共同未知",
            None,
            matched,
        )

    rule = best[0][0] if best else None
    bindings = best[0][1] if best else {}
    rule_id = str(rule.get("id")) if rule and rule.get("id") is not None else None

    if confidence < threshold and rule is None and not normalized.startswith("00-Inbox/"):
        return _result(
            "pending_review",
            policy["routing"]["pending_review"],
            owner,
            confidence,
            ["route_target_unresolved", "confidence below threshold"],
            "共同未知",
            None,
            matched,
        )

    if confidence < threshold:
        if normalized.startswith("00-Inbox/"):
            reasons = ["capture_pending_review"]
            if normalized.startswith("00-Inbox/unprocessed/"):
                reasons.insert(0, "unprocessed_inbox_capture")
            reasons.append("confidence below threshold")
            return _result(
                "pending_review",
                policy["routing"]["pending_review"],
                owner,
                confidence,
                reasons,
                "共同未知",
                rule_id,
                matched,
            )
        return _result(
            "pending_review",
            policy["routing"]["pending_review"],
            "unknown",
            confidence,
            ["confidence below threshold"],
            "共同未知",
            rule_id,
            matched,
        )

    if normalized.startswith("00-Inbox/"):
        reasons = ["capture_pending_review"]
        if normalized.startswith("00-Inbox/unprocessed/"):
            reasons.insert(0, "unprocessed_inbox_capture")
        return _result(
            "pending_review",
            policy["routing"]["pending_review"],
            owner,
            confidence,
            reasons,
            "共同未知",
            rule_id,
            matched,
        )

    if rule is not None:
        target = _target_directory(rule, bindings, owner, normalized)
        if target is None:
            return _result(
                "conflict", None, owner, confidence, ["route_target_unresolved"],
                "共同未知", None, matched,
            )
        if normalized.startswith("10-Projects/"):
            target = "10-Projects/" + owner
            reason = "explicit owner" if fm.get("owner") else "project path"
        else:
            root = next(
                (
                    candidate
                    for candidate in policy["routing"]["roots"]
                    if normalized == candidate
                    or normalized.startswith(candidate + "/")
                ),
                target,
            )
            target = root
            reason = "existing root"
        return _result(
            "route", target, owner, confidence, [reason], "共同已知",
            rule_id, matched,
        )

    return _result(
        "pending_review",
        policy["routing"]["pending_review"],
        owner,
        confidence,
        ["route_target_unresolved"],
        "共同未知",
        None, matched,
    )
