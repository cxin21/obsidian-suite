"""Per-session capability records, governance events, and legacy marker reads."""

import copy
import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time

import policy as governance_policy
import transaction
import vault_context


_STATE_DIR = os.environ.get("OBSIDIAN_SUITE_STATE_DIR") or os.path.join(
    os.path.expanduser("~"), ".config", "obsidian-suite"
)
SKILL_MARKER_TTL = float(os.environ.get("OBSIDIAN_SKILL_MARKER_TTL", "300"))
MAX_WRITES = 200
MAX_EVENTS = 500
CAPABILITIES = {"writing", "lifecycle", "link", "rollback"}
MANIFEST_CAPABILITIES = {"lifecycle", "link", "rollback"}
CAPABILITY_OPERATIONS = {
    "writing": {"create"},
    "lifecycle": {"create", "edit", "move", "restore"},
    "link": {"create", "edit"},
    "rollback": {"create", "edit", "move", "restore"},
}
_SHA256 = re.compile(r"[0-9a-f]{64}")
_PROCESS_STATE_LOCK = threading.RLock()
_STATE_LOCK_DEPTH = 0
_STATE_LOCK_HANDLE = None
_STATE_LOCK_PATH = None


def set_state_dir(directory):
    global _STATE_DIR
    _STATE_DIR = directory


def _session_key():
    session_id = os.environ.get("CLAUDE_CODE_SESSION_ID") or os.environ.get(
        "CLAUDE_SESSION_ID"
    ) or ""
    if session_id:
        return "sid-" + hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:16]
    transcript = os.environ.get("CLAUDE_TRANSCRIPT_PATH") or ""
    if transcript:
        value = os.path.abspath(transcript).lower().encode("utf-8")
        return "tx-" + hashlib.sha256(value).hexdigest()[:16]
    value = os.path.abspath(os.getcwd()).lower().encode("utf-8")
    return "cwd-" + hashlib.sha256(value).hexdigest()[:16]


def _state_file():
    return os.path.join(_STATE_DIR, "state-" + _session_key() + ".json")


def _key_file():
    return os.path.join(_STATE_DIR, "capability-hmac.key")


def _transaction_lock_file():
    state_path = os.path.abspath(_state_file())
    digest = hashlib.sha256(state_path.lower().encode("utf-8")).hexdigest()
    lock_dir = os.path.join(
        os.path.dirname(os.path.abspath(_STATE_DIR)), ".obsidian-suite-state-locks"
    )
    return os.path.join(lock_dir, digest + ".lock")


def _lock_handle(handle):
    handle.seek(0, os.SEEK_END)
    if handle.tell() == 0:
        handle.write(b"\0")
        handle.flush()
        os.fsync(handle.fileno())
    handle.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock_handle(handle):
    handle.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def _state_transaction():
    """Hold one reentrant process and cross-process lock for a state mutation."""
    global _STATE_LOCK_DEPTH, _STATE_LOCK_HANDLE, _STATE_LOCK_PATH
    with _PROCESS_STATE_LOCK:
        path = _transaction_lock_file()
        if _STATE_LOCK_DEPTH:
            if path != _STATE_LOCK_PATH:
                raise OSError("nested_state_directory_change")
            _STATE_LOCK_DEPTH += 1
            try:
                yield
            finally:
                _STATE_LOCK_DEPTH -= 1
            return

        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        handle = open(path, "a+b")
        try:
            _lock_handle(handle)
        except (OSError, IOError):
            handle.close()
            raise OSError("state_transaction_locked")
        _STATE_LOCK_HANDLE = handle
        _STATE_LOCK_PATH = path
        _STATE_LOCK_DEPTH = 1
        try:
            yield
        finally:
            _STATE_LOCK_DEPTH = 0
            _STATE_LOCK_HANDLE = None
            _STATE_LOCK_PATH = None
            try:
                _unlock_handle(handle)
            finally:
                handle.close()


def _load_capability_key(create=False):
    path = _key_file()
    if os.path.islink(path):
        return None
    try:
        with open(path, "rb") as handle:
            key = handle.read(33)
        return key if len(key) == 32 else None
    except FileNotFoundError:
        if not create:
            return None
    except OSError:
        return None
    os.makedirs(_STATE_DIR, mode=0o700, exist_ok=True)
    key = secrets.token_bytes(32)
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
    try:
        descriptor = os.open(path, flags, 0o600)
    except FileExistsError:
        return _load_capability_key(create=False)
    try:
        written = 0
        while written < len(key):
            written += os.write(descriptor, key[written:])
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return key


def _record_signature(key, record):
    payload = copy.deepcopy(record)
    payload.pop("hmac_sha256", None)
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hmac.new(key, encoded, hashlib.sha256).hexdigest()


def _record_is_authentic(key, record):
    signature = record.get("hmac_sha256")
    return bool(
        key
        and isinstance(signature, str)
        and _SHA256.fullmatch(signature)
        and hmac.compare_digest(signature, _record_signature(key, record))
    )


def _empty_state():
    return {
        "state_revision": 0,
        "skill_marker_at": 0,
        "capabilities_schema": 1,
        "capabilities": [],
        "accepted_manifests": [],
        "writes": [],
        "events": [],
        "last_active": time.time(),
    }


def _read_state_file():
    path = _state_file()
    if not os.path.exists(path):
        return _empty_state()
    try:
        with open(path, encoding="utf-8") as handle:
            value = json.load(handle)
        if not isinstance(value, dict):
            return _empty_state()
        if not isinstance(value.get("state_revision", 0), int):
            return _empty_state()
        value.setdefault("state_revision", 0)
        return value
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return _empty_state()


def load_state():
    return _read_state_file()


def save_state(value):
    try:
        with _state_transaction():
            path = _state_file()
            current = _read_state_file()
            candidate_revision = value.get("state_revision", 0)
            current_revision = current.get("state_revision", 0)
            if candidate_revision != current_revision:
                return False
            os.makedirs(_STATE_DIR, exist_ok=True)
            value = copy.deepcopy(value)
            value["state_revision"] = current_revision + 1
            value["last_active"] = time.time()
            temporary = path + ".tmp." + str(os.getpid())
            with open(temporary, "w", encoding="utf-8") as handle:
                json.dump(value, handle, ensure_ascii=False, sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
            return True
    except (OSError, TypeError, ValueError):
        return False


def _normalize_path(path):
    if not isinstance(path, str) or not path.strip():
        return ""
    return os.path.normcase(os.path.abspath(os.path.expanduser(path))).replace("\\", "/").rstrip("/")


def _configured_vaults():
    return [
        normalized
        for normalized in (
            _normalize_path(item) for item in vault_context.configured_vault_roots()
        )
        if normalized
    ]


def _governance_binding(root):
    context = vault_context.resolve_vault_context([root])
    if not context.root_abs or not context.vault_id or context.ambiguity:
        raise ValueError("vault_context_unavailable")
    try:
        current_policy = governance_policy.load_policy(context.root_abs)
    except (OSError, TypeError, ValueError, KeyError) as exc:
        raise ValueError("policy_binding_unavailable") from exc
    return context.vault_id, governance_policy.policy_digest(current_policy)


def _inside(path, root):
    return bool(path and root and (path == root or path.startswith(root + "/")))


def _is_inbox_capture(target, vaults):
    return any(
        _inside(target, _normalize_path(os.path.join(vault, "00-Inbox")))
        for vault in vaults
    )


def _accepted_manifest(value, key, manifest_id, capability):
    records = value.get("accepted_manifests", [])
    if not isinstance(records, list):
        return None
    for record in records:
        if (
            isinstance(record, dict)
            and record.get("manifest_id") == manifest_id
            and record.get("capability") == capability
            and _record_is_authentic(key, record)
        ):
            return record
    return None


def _accepted_manifest_is_current(record):
    try:
        current = governance_policy.load_policy(record["root"])
        policy_version = current["policy_version"]
        digest = governance_policy.policy_digest(current)
    except (KeyError, TypeError, ValueError):
        return False
    return (
        record.get("policy_version") == policy_version
        and record.get("policy_digest") == digest
    )


def accept_manifest(manifest, capability):
    """Authenticate an accepted Task 4 proposal for one maintenance capability."""
    if capability not in MANIFEST_CAPABILITIES:
        raise ValueError("manifest_capability_required")
    candidate = copy.deepcopy(manifest)
    if not isinstance(candidate, dict):
        raise ValueError("invalid_manifest")
    preflight = candidate.get("preflight")
    if not isinstance(preflight, dict) or not isinstance(preflight.get("root"), str):
        raise ValueError("invalid_manifest_root")
    root = transaction._canonical_root(preflight["root"])
    normalized_root = _normalize_path(root)
    if normalized_root not in _configured_vaults():
        raise ValueError("manifest_root_not_configured_vault")
    transaction._preflight_apply(root, candidate)
    current_policy = governance_policy.load_policy(root)
    policy_version = current_policy.get("policy_version")
    expected_policy_digest = governance_policy.policy_digest(current_policy)
    if (
        preflight.get("policy_version") != policy_version
        or candidate.get("policy_digest") != expected_policy_digest
    ):
        raise ValueError("manifest_policy_mismatch")
    target_bindings = {}
    for operation in candidate["operations"]:
        target = _normalize_path(os.path.join(root, *operation["target"].split("/")))
        source = operation.get("source")
        target_bindings[target] = {
            "operation": operation["type"],
            "operation_id": operation["operation_id"],
            "source": (
                _normalize_path(os.path.join(root, *source.split("/")))
                if isinstance(source, str)
                else None
            ),
            "source_expected_sha256": operation.get("expected_sha256"),
            "target_expected_sha256": operation.get("target_expected_sha256"),
        }
    targets = sorted(target_bindings)
    accepted = {
        "capability": capability,
        "manifest_id": candidate["manifest_id"],
        "policy_digest": candidate["policy_digest"],
        "policy_version": policy_version,
        "root": normalized_root,
        "targets": targets,
        "target_bindings": target_bindings,
        "operation_ids": [
            operation["operation_id"] for operation in candidate["operations"]
        ],
        "accepted_at": time.time(),
    }
    key = _load_capability_key(create=True)
    if key is None:
        raise OSError("capability_key_unavailable")
    accepted["hmac_sha256"] = _record_signature(key, accepted)
    with _state_transaction():
        value = load_state()
        records = [
            record
            for record in value.get("accepted_manifests", [])
            if isinstance(record, dict)
            and not (
                record.get("manifest_id") == accepted["manifest_id"]
                and record.get("capability") == capability
            )
        ]
        records.append(accepted)
        value["accepted_manifests"] = records
        if not save_state(value):
            raise OSError("manifest_acceptance_failed")
    return copy.deepcopy(accepted)


def drop_capability(capability, manifest_id=None, allowed_targets=None):
    if capability not in CAPABILITIES:
        raise ValueError("unsupported_capability:" + str(capability))
    if capability in MANIFEST_CAPABILITIES:
        if manifest_id is None:
            raise ValueError("manifest_required:" + capability)
        if not isinstance(manifest_id, str) or not _SHA256.fullmatch(manifest_id):
            raise ValueError("invalid_manifest_id")
        if allowed_targets is not None and not isinstance(allowed_targets, list):
            raise ValueError("invalid_allowed_targets:" + capability)
    elif manifest_id is not None:
        raise ValueError("manifest_not_allowed:writing")

    requested_targets = []
    for target in allowed_targets or []:
        normalized = _normalize_path(target)
        if not normalized:
            raise ValueError("invalid_allowed_target")
        if normalized not in requested_targets:
            requested_targets.append(normalized)
    vaults = _configured_vaults()
    if not vaults:
        raise ValueError("vault_required")

    key = _load_capability_key(create=True)
    if key is None:
        raise OSError("capability_key_unavailable")
    with _state_transaction():
        value = load_state()
        accepted = None
        if capability in MANIFEST_CAPABILITIES:
            accepted = _accepted_manifest(value, key, manifest_id, capability)
            if accepted is None or not _accepted_manifest_is_current(accepted):
                raise ValueError("manifest_not_accepted:" + manifest_id)
            accepted_targets = list(accepted.get("targets") or [])
            accepted_bindings = accepted.get("target_bindings")
            if (
                not isinstance(accepted_bindings, dict)
                or set(accepted_bindings) != set(accepted_targets)
            ):
                raise ValueError("manifest_operation_binding_missing:" + manifest_id)
            if requested_targets and sorted(requested_targets) != sorted(accepted_targets):
                raise ValueError("accepted_target_mismatch")
            targets = accepted_targets
            vaults = [accepted["root"]]
        else:
            targets = requested_targets
        if len(vaults) != 1:
            raise ValueError("ambiguous_vault_configuration")
        if any(not any(_inside(target, vault) for vault in vaults) for target in targets):
            raise ValueError("target_outside_vault")

        vault_id, current_policy_digest = _governance_binding(vaults[0])
        if accepted is not None and current_policy_digest != accepted.get("policy_digest"):
            raise ValueError("manifest_policy_mismatch")

        issued_at = time.time()
        record = {
            "capability": capability,
            "manifest_id": manifest_id,
            "allowed_targets": targets,
            "remaining_targets": list(targets),
            "vaults": vaults,
            "vault_id": vault_id,
            "target_bound": bool(targets),
            "policy_digest": current_policy_digest,
            "issued_at": issued_at,
            "nonce": secrets.token_hex(32),
            "remaining_uses": 1 if capability == "writing" else len(targets),
        }
        if accepted is not None:
            record["accepted_manifest_hmac"] = accepted["hmac_sha256"]
            record["target_bindings"] = copy.deepcopy(accepted["target_bindings"])
        record["hmac_sha256"] = _record_signature(key, record)
        capabilities = [
            item
            for item in value.get("capabilities", [])
            if isinstance(item, dict) and item.get("capability") != capability
        ]
        capabilities.append(record)
        value["capabilities_schema"] = 1
        value["capabilities"] = capabilities
        if capability == "writing":
            value["skill_marker_at"] = issued_at
        if not save_state(value):
            raise OSError("capability_drop_failed")
    return copy.deepcopy(record)


def _consume_record(value, index, record, target, key):
    capabilities = value.get("capabilities", [])
    if record.get("capability") == "writing":
        capabilities.pop(index)
        value["skill_marker_at"] = 0
    else:
        remaining = list(record.get("remaining_targets") or [])
        remaining.remove(target)
        record["remaining_targets"] = remaining
        record["remaining_uses"] = len(remaining)
        if not remaining:
            capabilities.pop(index)
        else:
            record["hmac_sha256"] = _record_signature(key, record)
    value["capabilities"] = capabilities
    return save_state(value)


def _claim_path(identity):
    digest = hashlib.sha256(
        (_session_key() + "\0" + identity).encode("utf-8")
    ).hexdigest()
    return os.path.join(_STATE_DIR, ".capability-claim-" + digest)


def _acquire_claim(identity):
    os.makedirs(_STATE_DIR, mode=0o700, exist_ok=True)
    path = _claim_path(identity)
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
    try:
        descriptor = os.open(path, flags, 0o600)
    except FileExistsError:
        return None
    try:
        payload = (str(os.getpid()) + "\n").encode("ascii")
        os.write(descriptor, payload)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    return path


def _release_claim(path):
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def _record_authorizes(value, key, capability, target, operation, record):
    if not _record_is_authentic(key, record):
        return False
    vaults = record.get("vaults")
    if not isinstance(vaults, list) or not any(_inside(target, vault) for vault in vaults):
        return False
    if record.get("vault_id") or record.get("policy_digest"):
        try:
            vault_id, current_policy_digest = _governance_binding(
                next(vault for vault in vaults if _inside(target, vault))
            )
        except (OSError, TypeError, ValueError, KeyError):
            return False
        if record.get("vault_id") and record.get("vault_id") != vault_id:
            return False
        if record.get("policy_digest") and record.get("policy_digest") != current_policy_digest:
            return False
    if capability == "writing":
        if record.get("remaining_uses") != 1:
            return False
        if record.get("target_bound"):
            return target in (record.get("remaining_targets") or [])
        return _is_inbox_capture(target, vaults)
    manifest_id = record.get("manifest_id")
    if not isinstance(manifest_id, str) or not _SHA256.fullmatch(manifest_id):
        return False
    accepted = _accepted_manifest(value, key, manifest_id, capability)
    if (
        accepted is None
        or not _accepted_manifest_is_current(accepted)
        or record.get("policy_digest") != accepted.get("policy_digest")
        or record.get("accepted_manifest_hmac") != accepted.get("hmac_sha256")
        or record.get("target_bindings") != accepted.get("target_bindings")
    ):
        return False
    bindings = accepted.get("target_bindings")
    if not isinstance(bindings, dict):
        return False
    binding = bindings.get(target)
    if not isinstance(binding, dict) or binding.get("operation") != operation:
        return False
    return target in (record.get("remaining_targets") or []) and target in (
        accepted.get("targets") or []
    )


def _consume_record_atomic(capability, target, operation, observed_record):
    identity = observed_record.get("hmac_sha256", "")
    claim = _acquire_claim(identity)
    if claim is None:
        return False
    try:
        try:
            with _state_transaction():
                value = load_state()
                key = _load_capability_key(create=False)
                capabilities = value.get("capabilities", [])
                if not isinstance(capabilities, list):
                    return False
                for index, record in enumerate(capabilities):
                    if (
                        isinstance(record, dict)
                        and record.get("capability") == capability
                        and record.get("hmac_sha256") == observed_record.get("hmac_sha256")
                        and _record_authorizes(
                            value, key, capability, target, operation, record
                        )
                    ):
                        return _consume_record(value, index, record, target, key)
                return False
        except OSError:
            return False
    finally:
        _release_claim(claim)


def _consume_legacy_atomic(target, observed_timestamp):
    claim = _acquire_claim("legacy\0" + str(observed_timestamp))
    if claim is None:
        return False
    try:
        try:
            with _state_transaction():
                value = load_state()
                timestamp = value.get("skill_marker_at", 0)
                if (
                    timestamp != observed_timestamp
                    or not isinstance(timestamp, (int, float))
                    or (time.time() - timestamp) > SKILL_MARKER_TTL
                    or not _is_inbox_capture(target, _configured_vaults())
                ):
                    return False
                value["skill_marker_at"] = 0
                return save_state(value)
        except OSError:
            return False
    finally:
        _release_claim(claim)


def find_dropped_manifest_capability(manifest_id):
    """Return the active dropped capability record for a manifest, or None."""
    if not isinstance(manifest_id, str) or not _SHA256.fullmatch(manifest_id):
        return None
    value = load_state()
    key = _load_capability_key(create=False)
    for record in value.get("capabilities", []):
        if (
            isinstance(record, dict)
            and record.get("manifest_id") == manifest_id
            and record.get("capability") in MANIFEST_CAPABILITIES
            and _record_is_authentic(key, record)
        ):
            return copy.deepcopy(record)
    return None


def consume_manifest_capability(manifest_id):
    """Remove the entire dropped capability record after successful apply.

    Unlike ``has_capability`` which consumes one target at a time for hook
    writes, the CLI apply path applies all operations atomically, so the
    complete record is consumed only after ``apply_manifest`` succeeds.
    """
    if not isinstance(manifest_id, str) or not _SHA256.fullmatch(manifest_id):
        raise ValueError("capability_not_dropped:" + str(manifest_id))
    with _state_transaction():
        value = load_state()
        key = _load_capability_key(create=False)
        capabilities = value.get("capabilities", [])
        index = None
        for i, record in enumerate(capabilities):
            if (
                isinstance(record, dict)
                and record.get("manifest_id") == manifest_id
                and record.get("capability") in MANIFEST_CAPABILITIES
                and _record_is_authentic(key, record)
            ):
                index = i
                break
        if index is None:
            raise ValueError("capability_not_dropped:" + manifest_id)
        capabilities.pop(index)
        value["capabilities"] = capabilities
        if not save_state(value):
            raise OSError("capability_consume_failed")
    return True

def has_capability(capability, target, operation):
    if capability not in CAPABILITIES or operation not in CAPABILITY_OPERATIONS.get(capability, set()):
        return False
    normalized_target = _normalize_path(target)
    if not normalized_target:
        return False
    value = load_state()
    capabilities = value.get("capabilities", [])
    if isinstance(capabilities, list):
        key = _load_capability_key(create=False)
        for record in capabilities:
            if not isinstance(record, dict) or record.get("capability") != capability:
                continue
            if not _record_authorizes(
                value, key, capability, normalized_target, operation, record
            ):
                return False
            return _consume_record_atomic(
                capability, normalized_target, operation, record
            )

    if (
        capability == "writing"
        and operation == "create"
        and "capabilities_schema" not in value
        and _is_inbox_capture(normalized_target, _configured_vaults())
        and has_valid_skill_marker()
    ):
        return _consume_legacy_atomic(
            normalized_target, value.get("skill_marker_at", 0)
        )
    return False


def find_batch_event(batch_id):
    """Return the latest persisted event for a batch without mutating state."""
    if not isinstance(batch_id, str) or not batch_id:
        return None
    value = load_state()
    events = value.get("events", [])
    if not isinstance(events, list):
        return None
    for event in reversed(events):
        if isinstance(event, dict) and event.get("batch_id") == batch_id:
            return copy.deepcopy(event)
    return None


def mark_effect_unknown(batch_id, reason, target=None):
    """Persist an auditable unknown-effect observation; never claims success."""
    if not isinstance(batch_id, str) or not batch_id.strip():
        raise ValueError("invalid_batch_id")
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("invalid_effect_unknown_reason")
    event = {
        "event": "effect_unknown",
        "batch_id": batch_id,
        "reason": reason,
    }
    if target:
        event["target"] = target
    log_event(event)
    return True


def drop_skill_marker():
    """Write the legacy marker for old callers; new hooks use ``drop_capability``."""
    try:
        with _state_transaction():
            value = load_state()
            value.pop("capabilities_schema", None)
            value.pop("capabilities", None)
            value["skill_marker_at"] = time.time()
            return save_state(value)
    except OSError:
        return False


def has_valid_skill_marker():
    path = _state_file()
    try:
        with open(path, encoding="utf-8") as handle:
            value = json.load(handle)
        timestamp = value.get("skill_marker_at", 0)
        return isinstance(timestamp, (int, float)) and (time.time() - timestamp) <= SKILL_MARKER_TTL
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, AttributeError):
        return False


def log_event(event):
    if not isinstance(event, dict):
        raise ValueError("invalid_event")
    entry = copy.deepcopy(event)
    entry.setdefault("at", time.time())
    try:
        with _state_transaction():
            value = load_state()
            events = value.get("events", [])
            if not isinstance(events, list):
                events = []
            events.append(entry)
            value["events"] = events[-MAX_EVENTS:]
            if not save_state(value):
                raise OSError("event_log_failed")
    except OSError as exc:
        if str(exc) == "event_log_failed":
            raise
        raise OSError("event_log_failed") from exc


def log_bypass(reason, target, actor):
    log_event(
        {
            "event": "bypass",
            "reason": reason,
            "target": target,
            "actor": actor,
        }
    )


def log_write(path):
    try:
        with _state_transaction():
            value = load_state()
            writes = value.get("writes", [])
            if not isinstance(writes, list):
                writes = []
            writes.append({"path": path, "at": time.time()})
            value["writes"] = writes[-MAX_WRITES:]
            return save_state(value)
    except OSError:
        return False
