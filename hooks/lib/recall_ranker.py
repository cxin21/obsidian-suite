"""Deterministic, explainable ranking for recall candidates."""

import copy


def score_breakdown(note_meta: dict, query: dict) -> dict:
    query = query or {}
    breakdown = {
        "owner": 0.0,
        "project": 0.0,
        "explicit link": 0.0,
        "kind": 0.0,
        "source/confidence": 0.0,
        "freshness": 0.0,
        "lexical": 0.0,
        "missing owner": 0.0,
    }
    if query.get("owner") and note_meta.get("owner") == query["owner"]:
        breakdown["owner"] = 50.0
    if query.get("project") and note_meta.get("project") == query["project"]:
        breakdown["project"] = 40.0
    if note_meta.get("path") in set(query.get("linked_paths") or []):
        breakdown["explicit link"] = 30.0
    if note_meta.get("path") in set(query.get("moc_paths") or []):
        breakdown["explicit link"] = max(breakdown["explicit link"], 25.0)
    if query.get("requested_kind") and note_meta.get("kind") == query["requested_kind"]:
        breakdown["kind"] = 20.0
    confidence = note_meta.get("confidence", 0.0)
    try:
        breakdown["source/confidence"] = float(confidence) * 5.0
    except (TypeError, ValueError):
        breakdown["source/confidence"] = 0.0
    if note_meta.get("source_layer") in {"index", "moc"}:
        breakdown["source/confidence"] += 3.0
    if note_meta.get("status") == "active":
        breakdown["freshness"] = 4.0
    elif note_meta.get("status") in {"archived", "superseded"}:
        breakdown["freshness"] = -20.0
    terms = []
    text = (
        str(note_meta.get("title", ""))
        + " "
        + str(note_meta.get("body", ""))
        + " "
        + " ".join(note_meta.get("tags") or [])
    ).lower()
    for term in query.get("keywords") or []:
        if term and term.lower() in text:
            terms.append(term.lower())
    breakdown["lexical"] = min(15.0, len(set(terms)) * 3.0)
    if not note_meta.get("owner") or note_meta.get("owner") == "unknown":
        breakdown["missing owner"] = -2.0
    return breakdown


def score_note(note_meta: dict, query: dict) -> float:
    return float(sum(score_breakdown(note_meta, query).values()))


def rank_candidates(notes: list[dict], query: dict, limit: int = 8) -> list[dict]:
    ranked = []
    for note_meta in notes:
        candidate = copy.deepcopy(note_meta)
        candidate["score_breakdown"] = score_breakdown(candidate, query)
        candidate["score"] = score_note(candidate, query)
        candidate["historical"] = candidate.get("status") in {"archived", "superseded"}
        reasons = [
            key + ":" + str(value)
            for key, value in candidate["score_breakdown"].items()
            if value > 0
        ]
        if candidate.get("path") in set((query or {}).get("linked_paths") or []):
            reasons.append("explicit link")
        candidate["reasons"] = reasons or ["stable path tie-break"]
        ranked.append(candidate)
    ranked.sort(
        key=lambda item: (
            item["historical"],
            -item["score"],
            str(item.get("path", "")).casefold(),
        )
    )
    return ranked[: max(0, int(limit))]
