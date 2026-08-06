#!/usr/bin/env python3
"""Read-only installation and Vault health diagnostic."""

import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))

import onboarding
import policy
import snapshot_service
import state
from vault_context import resolve_vault_context


def _hooks_check():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hooks.json")
    missing = []
    try:
        with open(path, encoding="utf-8") as handle:
            configuration = json.load(handle)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return {"ok": False, "error": "hooks_manifest_invalid:" + str(exc), "missing": []}
    for group in (configuration.get("hooks") or {}).values():
        for entry in group if isinstance(group, list) else []:
            for hook in entry.get("hooks", []) if isinstance(entry, dict) else []:
                command = hook.get("command", "") if isinstance(hook, dict) else ""
                match = re.search(r"hooks[/\\]([^\"']+\.py)", command)
                if match:
                    candidate = os.path.join(os.path.dirname(path), match.group(1))
                    if not os.path.isfile(candidate):
                        missing.append(match.group(1))
    return {"ok": not missing, "missing": sorted(set(missing))}


def _context_check(context):
    return {
        "vault_id": context.vault_id,
        "root_abs": context.root_abs,
        "configured": context.configured,
        "exists": context.exists,
        "is_reparse_free": context.is_reparse_free,
        "ambiguity": list(context.ambiguity),
        "ok": bool(
            context.root_abs
            and context.exists
            and context.is_reparse_free
            and not context.ambiguity
        ),
    }


def _state_check():
    state_dir = state._STATE_DIR
    state_files = []
    unknown = []
    if os.path.isdir(state_dir):
        try:
            state_files = [
                name for name in os.listdir(state_dir) if name.startswith("state-")
            ]
        except OSError:
            state_files = []
        for name in state_files:
            try:
                with open(os.path.join(state_dir, name), encoding="utf-8") as handle:
                    value = json.load(handle)
                unknown.extend(
                    event
                    for event in value.get("events", [])
                    if isinstance(event, dict) and event.get("event") == "effect_unknown"
                )
            except (OSError, UnicodeDecodeError, json.JSONDecodeError, AttributeError):
                continue
    return {
        "path": state_dir,
        "exists": os.path.isdir(state_dir),
        "state_files": len(state_files),
        "effect_unknown": len(unknown),
        "ok": not unknown,
    }


def _transaction_check():
    state_dir = os.environ.get("OBSIDIAN_SUITE_STATE_DIR", "").strip()
    if not state_dir or not os.path.isdir(state_dir):
        return {"pending": [], "ok": True}
    pending = []
    try:
        for name in os.listdir(state_dir):
            if not (name.startswith("transactions-") and name.endswith(".jsonl")):
                continue
            path = os.path.join(state_dir, name)
            latest = {}
            malformed = False
            with open(path, encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        event = json.loads(line)
                    except json.JSONDecodeError:
                        malformed = True
                        continue
                    if not isinstance(event, dict):
                        malformed = True
                        continue
                    event_type = event.get("event", "unknown")
                    manifest_id = (
                        event.get("manifest_id")
                        or (event.get("binding") or {}).get("manifest_id")
                    )
                    if manifest_id:
                        latest[manifest_id] = event_type
            if malformed:
                pending.append(name + ":malformed")
            for manifest_id, event_type in latest.items():
                if event_type not in {"rolled_back", "completed"}:
                    pending.append(name + ":" + manifest_id[:12] + ":" + event_type)
    except OSError:
        pending.append("transaction_state_unreadable")
    return {"pending": sorted(set(pending)), "ok": not pending}


def inspect():
    onboarding_status = onboarding.inspect()
    context = resolve_vault_context()
    context_status = _context_check(context)
    contract = policy.load_policy_contract(context)
    checks = {
        "hooks_manifest": _hooks_check(),
        "VaultContext": context_status,
        "PolicyContract": {
            "status": contract.status,
            "source_path": contract.source_path,
            "source_role": contract.source_role,
            "policy_version": contract.policy_version,
            "policy_digest": contract.policy_digest,
            "errors": list(contract.errors),
            "warnings": list(contract.warnings),
            "ok": contract.status == "ready",
        },
        "state_dir": _state_check(),
        "transactions": _transaction_check(),
    }
    if context_status["ok"]:
        snapshot = snapshot_service.get_snapshot(
            context,
            contract,
            snapshot_service.SnapshotBudget(
                max_files_scanned=1,
                max_bytes_read=1024 * 1024,
                max_wall_time_ms=250,
                max_result_items=1,
            ),
        )
        checks["snapshot"] = {
            "status": snapshot.status,
            "files_scanned": snapshot.files_scanned,
            "bytes_read": snapshot.bytes_read,
            "elapsed_ms": snapshot.elapsed_ms,
            "snapshot_digest": snapshot.snapshot_digest,
            "ok": snapshot.status in {"complete", "partial"},
        }
    else:
        checks["snapshot"] = {
            "status": "not_run",
            "files_scanned": 0,
            "bytes_read": 0,
            "elapsed_ms": 0,
            "snapshot_digest": "",
            "ok": False,
        }

    next_steps = list(onboarding_status.get("next_steps") or [])
    if checks["state_dir"].get("effect_unknown"):
        next_steps.append("Inspect effect_unknown events before retrying or claiming a completed write.")
    if checks["transactions"].get("pending"):
        next_steps.append("Review unfinished transaction evidence before starting another maintenance operation.")
    return {
        "status": onboarding_status.get("status"),
        "mode": onboarding_status.get("mode", "capture_only"),
        "read_only": True,
        "formal_writes": onboarding_status.get("formal_writes", "blocked"),
        "checks": checks,
        "next_steps": list(dict.fromkeys(next_steps)),
        "writes": 0,
        "would_write": [],
    }


def main():
    sys.stdin.read()
    sys.stdout.write(json.dumps(inspect(), ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
