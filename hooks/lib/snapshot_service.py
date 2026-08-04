"""Bounded, read-only Vault snapshots shared by recall and maintenance callers."""

import copy
import hashlib
import json
import os
import time
from dataclasses import dataclass
from typing import Optional

import transaction


@dataclass(frozen=True)
class SnapshotBudget:
    max_files_scanned: int
    max_bytes_read: int
    max_wall_time_ms: int
    max_result_items: int


@dataclass(frozen=True)
class SnapshotResult:
    status: str
    vault_id: str
    policy_digest: Optional[str]
    policy_version: object
    policy_status: dict
    notes: dict
    indexes: tuple
    mocs: tuple
    malformed: tuple
    files_scanned: int
    bytes_read: int
    elapsed_ms: int
    snapshot_digest: str


_CACHE = {}


def clear_cache():
    _CACHE.clear()


def _now_ms(start):
    return int((time.monotonic() - start) * 1000)


def _failed(context, contract, start):
    return SnapshotResult(
        status="failed",
        vault_id=getattr(context, "vault_id", None) or "",
        policy_digest=getattr(contract, "policy_digest", None),
        policy_version=getattr(contract, "policy_version", None),
        policy_status=_policy_status(contract),
        notes={},
        indexes=(),
        mocs=(),
        malformed=(),
        files_scanned=0,
        bytes_read=0,
        elapsed_ms=_now_ms(start),
        snapshot_digest="",
    )


def _valid_budget(budget):
    return all(
        isinstance(getattr(budget, field, None), int)
        and not isinstance(getattr(budget, field, None), bool)
        and getattr(budget, field) > 0
        for field in (
            "max_files_scanned",
            "max_bytes_read",
            "max_wall_time_ms",
            "max_result_items",
        )
    )


def _relative(root, path):
    return os.path.relpath(path, root).replace("\\", "/")


def _inventory(root, start, budget):
    import recall as recall_module

    runtime_dirs = set(recall_module.RUNTIME_DIRS)
    inventory = {}
    pending = [root]
    while pending:
        if _now_ms(start) >= budget.max_wall_time_ms:
            return inventory, False
        directory = pending.pop()
        if transaction._is_reparse(directory):
            continue
        try:
            entries = sorted(os.scandir(directory), key=lambda entry: entry.name.casefold())
        except OSError:
            continue
        for entry in entries:
            if _now_ms(start) >= budget.max_wall_time_ms:
                return inventory, False
            if entry.name in runtime_dirs or entry.name.startswith("."):
                continue
            if transaction._is_reparse(entry.path):
                continue
            try:
                if entry.is_dir(follow_symlinks=False):
                    pending.append(entry.path)
                    continue
                if not entry.is_file(follow_symlinks=False) or not entry.name.lower().endswith(".md"):
                    continue
                stat_result = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            relative = _relative(root, entry.path)
            inventory[relative] = (
                int(stat_result.st_size),
                int(getattr(stat_result, "st_mtime_ns", int(stat_result.st_mtime * 1_000_000_000))),
                int(getattr(stat_result, "st_ctime_ns", int(stat_result.st_ctime * 1_000_000_000))),
            )
    return inventory, True


def _policy_status(contract):
    return {
        "ok": getattr(contract, "status", None) == "ready",
        "policy_version": getattr(contract, "policy_version", None),
        "policy_digest": getattr(contract, "policy_digest", None),
        "errors": list(getattr(contract, "errors", ()) or ()),
        "warnings": list(getattr(contract, "warnings", ()) or ()),
        "read_only": True,
    }


def _policy_identity(contract):
    material = {
        "policy_digest": getattr(contract, "policy_digest", None),
        "policy_version": getattr(contract, "policy_version", None),
        "status": getattr(contract, "status", None),
        "errors": sorted(getattr(contract, "errors", ()) or ()),
        "warnings": sorted(getattr(contract, "warnings", ()) or ()),
    }
    return hashlib.sha256(
        json.dumps(material, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _digest(notes, policy_status, malformed):
    material = {
        "notes": {
            path: {
                key: value
                for key, value in meta.items()
                if key not in {"body", "frontmatter", "_content"}
            }
            for path, meta in sorted(notes.items(), key=lambda item: item[0].casefold())
        },
        "malformed": sorted(malformed),
        "policy": {
            "policy_version": policy_status.get("policy_version"),
            "policy_digest": policy_status.get("policy_digest"),
            "errors": sorted(policy_status.get("errors") or []),
        },
    }
    encoded = json.dumps(material, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def get_snapshot(context, contract, budget: SnapshotBudget) -> SnapshotResult:
    """Return a bounded snapshot; this function never writes Vault or state files."""
    start = time.monotonic()
    if not _valid_budget(budget):
        return _failed(context, contract, start)
    root = getattr(context, "root_abs", None)
    if (
        not root
        or not getattr(context, "vault_id", None)
        or not getattr(context, "exists", False)
        or not getattr(context, "is_reparse_free", False)
        or getattr(context, "ambiguity", ())
        or not os.path.isdir(root)
    ):
        return _failed(context, contract, start)

    try:
        import recall as recall_module

        inventory, inventory_complete = _inventory(root, start, budget)
        policy_digest = getattr(contract, "policy_digest", None)
        evaluation_date = time.strftime("%Y-%m-%d")
        cache_key = (context.vault_id, _policy_identity(contract), evaluation_date)
        cached = _CACHE.get(cache_key)
        cached_inventory = (cached or {}).get("inventory", {})
        cached_notes = (cached or {}).get("notes", {})
        notes = {}
        malformed = []
        bytes_read = 0
        files_scanned = 0
        status = "complete" if inventory_complete else "partial"

        for relative in sorted(inventory, key=str.casefold):
            if _now_ms(start) >= budget.max_wall_time_ms:
                status = "partial"
                break
            if files_scanned >= budget.max_files_scanned or len(notes) >= budget.max_result_items:
                status = "partial"
                break
            files_scanned += 1
            path = os.path.join(root, *relative.split("/"))
            fingerprint = inventory[relative]
            if cached_inventory.get(relative) == fingerprint and relative in cached_notes:
                notes[relative] = copy.deepcopy(cached_notes[relative])
                continue
            if bytes_read + fingerprint[0] > budget.max_bytes_read:
                status = "partial"
                break
            try:
                with open(path, "rb") as handle:
                    raw = handle.read(budget.max_bytes_read - bytes_read + 1)
                if len(raw) > budget.max_bytes_read - bytes_read:
                    status = "partial"
                    break
                content = raw.decode("utf-8")
            except (OSError, UnicodeDecodeError):
                malformed.append(relative)
                status = "partial"
                continue
            bytes_read += len(raw)
            meta = recall_module._note_meta(relative, content)
            try:
                recall_module._annotate_note(
                    meta,
                    getattr(contract, "policy", None),
                    _policy_status(contract),
                    evaluation_date,
                )
            except (TypeError, ValueError, KeyError):
                meta.update(
                    {
                        "validation_status": "unknown",
                        "route_status": "unknown",
                        "authority_status": "unknown",
                        "reason_codes": ["governance_evaluation_unavailable"],
                    }
                )
            notes[relative] = meta
            if meta.get("malformed"):
                malformed.append(relative)

        if status == "complete" and len(notes) != len(inventory):
            status = "partial"
        if status == "complete":
            _CACHE[cache_key] = {
                "inventory": copy.deepcopy(inventory),
                "notes": copy.deepcopy(notes),
            }
        malformed = sorted(
            set(malformed)
            | {
                path
                for path, meta in notes.items()
                if meta.get("malformed")
            }
        )
        indexes = tuple(sorted(
            path for path, item in notes.items() if item.get("source_layer") == "index"
        ))
        mocs = tuple(sorted(
            path for path, item in notes.items() if item.get("source_layer") == "moc"
        ))
        policy_status = _policy_status(contract)
        return SnapshotResult(
            status=status,
            vault_id=context.vault_id,
            policy_digest=policy_digest,
            policy_version=getattr(contract, "policy_version", None),
            policy_status=policy_status,
            notes=notes,
            indexes=indexes,
            mocs=mocs,
            malformed=tuple(malformed),
            files_scanned=files_scanned,
            bytes_read=bytes_read,
            elapsed_ms=_now_ms(start),
            snapshot_digest=_digest(notes, policy_status, malformed),
        )
    except (OSError, TypeError, ValueError, KeyError):
        return _failed(context, contract, start)
