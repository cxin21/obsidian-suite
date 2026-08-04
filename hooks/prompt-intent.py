#!/usr/bin/env python3
"""UserPromptSubmit intent hints for governed capture and recall."""

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))

import context as prompt_context
import onboarding
import recall


CAPTURE_KEYWORDS = ("记一下", "写个", "写一篇", "保存", "沉淀", "笔记", "记录")
CAPTURE_CONTEXT = (
    "Capture request detected. Use Skill(obsidian-suite:writing) to create one note under "
    "00-Inbox/unprocessed/. Fast path: capture -> classify -> validate -> canonical candidate "
    "or pending review. The user supplies content and intent; the system derives links, "
    "freshness, MOC candidates, and review reasons. Interrupt only for owner ambiguity, route "
    "conflict, formal schema failure, supersede, archive, or overwrite risk."
)
RECALL_CONTEXT = (
    "Recall request detected. Read INDEX or the relevant MOC first, then open a bounded "
    "set of canonical notes. Recall is read-only and does not apply link or archive changes."
)


def _onboarding_metadata() -> dict:
    status = onboarding.inspect()
    return {
        "status": status["status"],
        "vault_count": status["vault_count"],
        "formal_writes": status["formal_writes"],
        "source_errors": status["source_errors"],
        "next_steps": status["next_steps"],
        "read_only": status["read_only"],
    }


def _response(data, additional_context, obsidian_suite):
    payload = dict(data)
    payload["hookSpecificOutput"] = {
        "hookEventName": "UserPromptSubmit",
        "additionalContext": additional_context,
    }
    payload["obsidian_suite"] = obsidian_suite
    return payload


def _has_capture_intent(prompt: str) -> bool:
    return any(keyword in (prompt or "") for keyword in CAPTURE_KEYWORDS)


def _capture_metadata(prompt: str, raw_context: dict | None) -> dict:
    current = dict(raw_context or {})
    clarification = prompt_context.first_capture_clarification(current)
    missing_context = [clarification["field"]] if clarification else []
    try:
        quadrant = prompt_context.classify_quadrant(current, missing_context)
        review_reasons = (
            [clarification["reason"]] if clarification else ["capture_pending_review"]
        )
        capture_status = "pending_review"
    except ValueError:
        quadrant = None
        clarification = None
        missing_context = []
        review_reasons = ["invalid_quadrant"]
        capture_status = "blocked"
    metadata = {
        "event": "capture_intent",
        "intent": "capture",
        "quadrant": quadrant,
        "missing_context": missing_context,
        "clarification_count": 1 if clarification else 0,
        "capture": {"status": capture_status},
        "capture_status": capture_status,
        "authority": {"status": "temporary", "canonical": False},
        "authority_status": "temporary",
        "review_reasons": review_reasons,
        "onboarding": _onboarding_metadata(),
    }
    if clarification:
        metadata["clarification_field"] = clarification["field"]
        metadata["clarification_question"] = clarification["question"]
    return metadata


def _capture_context(metadata: dict) -> str:
    onboarding_status = metadata["onboarding"]["status"]
    if onboarding_status == "needs_setup":
        prefix = (
            "obsidian-suite needs a Vault configuration before it can govern notes. "
            "Set OBSIDIAN_VAULT_PATH or start Claude Code from the Vault root. "
        )
    elif onboarding_status in {"policy_missing", "projection_drift", "capture_only"}:
        prefix = (
            "obsidian-suite is in capture-only mode: Inbox capture is allowed, "
            "but formal writes remain blocked until the Vault policy and source projections are synchronized. "
        )
    elif onboarding_status in {"policy_invalid", "blocked"}:
        prefix = (
            "obsidian-suite onboarding is blocked by its policy or Vault configuration. "
        )
    else:
        prefix = ""
    question = metadata.get("clarification_question")
    if not question:
        return prefix + CAPTURE_CONTEXT
    return prefix + CAPTURE_CONTEXT + " Ask at most one clarification question: " + question


def main():
    raw = sys.stdin.read()
    try:
        data = json.loads(raw)
    except Exception:
        sys.stdout.write(raw)
        return 0

    prompt = data.get("prompt") or ""
    raw_context = data.get("context") or {}

    if _has_capture_intent(prompt):
        metadata = _capture_metadata(prompt, raw_context)
        sys.stdout.write(
            json.dumps(
                _response(data, _capture_context(metadata), metadata),
                ensure_ascii=False,
            )
        )
        return 0

    query = recall.parse_recall_query(prompt, raw_context)
    if query["intent"] == "recall":
        try:
            normalized_quadrant = prompt_context.normalize_quadrant(query["quadrant"])
        except ValueError:
            normalized_quadrant = "共同未知"
        query["quadrant"] = normalized_quadrant
        sys.stdout.write(
            json.dumps(
                _response(
                    data,
                    RECALL_CONTEXT,
                    {
                        "event": "recall_intent",
                        "intent": query["intent"],
                        "query": query,
                        "quadrant": normalized_quadrant,
                        "read_budget": recall.READ_BUDGET,
                        "onboarding": _onboarding_metadata(),
                    },
                ),
                ensure_ascii=False,
            )
        )
        return 0

    sys.stdout.write(raw)
    return 0


if __name__ == "__main__":
    sys.exit(main())
