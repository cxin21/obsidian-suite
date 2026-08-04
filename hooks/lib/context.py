"""Shared quadrant classification helpers for governed note workflows."""

QUADRANTS = ("共同已知", "我的未知", "你的未知", "共同未知")

_LEGACY_QUADRANTS = {
    "未知未知": "共同未知",
    "你的已知、我的未知": "我的未知",
}

_COMPLETE_FIELDS = ("target", "background", "deliverable", "boundary")
_OWNER_FIELDS = ("owner", "project", "domain", "knowledge_domain")
_CLARIFICATION_PRIORITY = ("owner",) + _COMPLETE_FIELDS
_CLARIFICATION_QUESTIONS = {
    "owner": "这条内容属于哪个 owner 或知识域？",
    "target": "这条内容的目标对象或主题是什么？",
    "background": "这条内容的背景或上下文是什么？",
    "deliverable": "你希望这次 Capture 产出什么？",
    "boundary": "这次 Capture 的边界是什么？",
}
_CLARIFICATION_REASONS = {
    "owner": "owner_ambiguous",
    "target": "target_missing",
    "background": "background_missing",
    "deliverable": "deliverable_missing",
    "boundary": "boundary_missing",
}


def normalize_quadrant(value: str | None) -> str:
    """Return one canonical quadrant label or raise ValueError."""
    if not isinstance(value, str):
        raise ValueError("invalid_quadrant")
    normalized = value.strip()
    if not normalized:
        raise ValueError("invalid_quadrant")
    normalized = _LEGACY_QUADRANTS.get(normalized, normalized)
    if normalized not in QUADRANTS:
        raise ValueError("invalid_quadrant")
    return normalized


def classify_quadrant(context: dict, missing_context: list[str]) -> str:
    """Classify a prompt without writing to the Vault."""
    current = dict(context or {})
    explicit = current.get("quadrant")
    if explicit is not None and str(explicit).strip():
        return normalize_quadrant(explicit)
    if all(isinstance(current.get(field), str) and current[field].strip() for field in _COMPLETE_FIELDS):
        return "共同已知"
    if list(missing_context or []):
        return "我的未知"
    if any(isinstance(current.get(field), str) and current[field].strip() for field in ("experiment", "hypothesis")):
        return "你的未知"
    return "共同未知"


def ordered_capture_gaps(context: dict | None) -> list[str]:
    """Return capture clarification candidates in stable priority order."""
    current = dict(context or {})
    complete = all(
        isinstance(current.get(field), str) and current[field].strip()
        for field in _COMPLETE_FIELDS
    )
    gaps = []
    if not complete and not any(
        isinstance(current.get(field), str) and current[field].strip()
        for field in _OWNER_FIELDS
    ):
        gaps.append("owner")
    for field in _COMPLETE_FIELDS:
        if not (isinstance(current.get(field), str) and current[field].strip()):
            gaps.append(field)
    return [field for field in _CLARIFICATION_PRIORITY if field in gaps]


def first_capture_clarification(context: dict | None) -> dict | None:
    """Return the one allowed result-changing clarification for Capture."""
    gaps = ordered_capture_gaps(context)
    if not gaps:
        return None
    field = gaps[0]
    return {
        "field": field,
        "question": _CLARIFICATION_QUESTIONS[field],
        "reason": _CLARIFICATION_REASONS[field],
    }
