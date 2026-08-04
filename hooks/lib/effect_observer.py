"""Bounded, read-only post-tool effect observation for mutation batches."""

import hashlib
import os
import secrets
from dataclasses import asdict


def _absolute(path):
    return os.path.abspath(os.path.expanduser(path))


def _key(path):
    return os.path.normcase(_absolute(path)).replace("\\", "/").casefold()


def _targets(tool_name, tool_input):
    if tool_name in {"Write", "Edit"}:
        target = tool_input.get("file_path")
        return [target] if isinstance(target, str) and target.strip() else []
    if tool_name == "MultiEdit":
        edits = tool_input.get("edits")
        if not isinstance(edits, list):
            return []
        return [
            edit.get("file_path")
            for edit in edits
            if isinstance(edit, dict)
            and isinstance(edit.get("file_path"), str)
            and edit.get("file_path").strip()
        ]
    return []


def _sha256(path):
    try:
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest(), None
    except (OSError, UnicodeError) as exc:
        return None, "target_read_failed:" + str(exc)


def observe_tool_effect(data, *, expected_event=None, envelope=None, governed=None):
    """Return ``(observation_event, unknowns)`` without writing any files."""
    tool_name = data.get("tool_name")
    tool_input = data.get("tool_input") or {}
    expected = (
        [asdict(mutation) for mutation in envelope.mutations]
        if envelope is not None
        else (expected_event or {}).get("mutations") or []
    )
    by_target = {}
    for mutation in expected:
        if isinstance(mutation, dict) and isinstance(mutation.get("target_abs"), str):
            by_target.setdefault(_key(mutation["target_abs"]), []).append(mutation)

    raw_targets = _targets(tool_name, tool_input)
    target_keys = []
    for target in raw_targets:
        if not isinstance(target, str):
            continue
        if callable(governed) and not governed(target):
            continue
        key = _key(target)
        if key not in target_keys:
            target_keys.append(key)

    batch_id = data.get("batch_id") or (
        envelope.batch_id if envelope is not None else (expected_event or {}).get("batch_id")
    )
    if not isinstance(batch_id, str) or not batch_id.strip():
        batch_id = "post-" + secrets.token_hex(12)
    event_id = data.get("event_id") or (
        envelope.event_id if envelope is not None else (expected_event or {}).get("event_id")
    )
    if not isinstance(event_id, str) or not event_id.strip():
        event_id = "post-" + secrets.token_hex(12)

    mutations = []
    unknowns = []
    for key in target_keys:
        target = next(target for target in raw_targets if _key(target) == key)
        actual_sha256, read_error = _sha256(target)
        expected_mutations = by_target.get(key)
        if not expected_mutations:
            expected_mutations = [
                {} for candidate in raw_targets if _key(candidate) == key
            ] or [{}]
        for expected_mutation in expected_mutations:
            expected_sha256 = expected_mutation.get("proposed_sha256")
            if read_error:
                status = "effect_unknown"
                reason = read_error
            elif not expected_sha256:
                status = "effect_unknown"
                reason = "pre_tool_evidence_missing"
            elif actual_sha256 != expected_sha256:
                status = "effect_drift"
                reason = "post_image_hash_mismatch"
            else:
                status = "observed"
                reason = None
            result = {
                "target_abs": _absolute(target),
                "source_index": expected_mutation.get("source_index"),
                "expected_sha256": expected_sha256,
                "actual_sha256": actual_sha256,
                "status": status,
            }
            if reason:
                result["reason"] = reason
            mutations.append(result)
            if status == "effect_unknown":
                unknowns.append((target, reason))

    return (
        {
            "event": "governance_post_observation",
            "event_id": event_id,
            "batch_id": batch_id,
            "tool_name": tool_name,
            "mutations": mutations,
            "read_only": True,
        },
        unknowns,
    )
