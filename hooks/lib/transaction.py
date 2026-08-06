"""Reversible, content-addressed filesystem transactions for a vault root."""

import copy
import datetime
import errno
import hashlib
import hmac
import json
import ntpath
import os
import pathlib
import posixpath
import re
import secrets
import stat
import tempfile

import policy as governance_policy


SUPPORTED_OPERATIONS = frozenset({"create", "edit", "move", "restore"})
_OPERATION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_RUNTIME_OPERATION_KEYS = frozenset({"backup_file", "post_sha256"})


def _canonical_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _json_copy(value):
    try:
        return json.loads(json.dumps(value, ensure_ascii=False))
    except (TypeError, ValueError) as exc:
        raise ValueError("manifest_not_json_serializable") from exc


def _sha256_bytes(content):
    return hashlib.sha256(content).hexdigest()


def _sha256_json(value):
    return _sha256_bytes(_canonical_json(value).encode("utf-8"))


def _is_reparse(path):
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return False
    if stat.S_ISLNK(info.st_mode) or os.path.islink(path):
        return True
    isjunction = getattr(os.path, "isjunction", None)
    if isjunction is not None and isjunction(path):
        return True
    attributes = getattr(info, "st_file_attributes", 0)
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _reject_reparse_chain(root, candidate):
    root = os.path.abspath(root)
    candidate = os.path.abspath(candidate)
    try:
        relative = os.path.relpath(candidate, root)
    except ValueError as exc:
        raise ValueError("unsafe_path:" + candidate) from exc
    current = root
    if _is_reparse(current):
        raise ValueError("reparse_point:" + current)
    if relative == os.curdir:
        return
    for part in relative.split(os.sep):
        current = os.path.join(current, part)
        if os.path.lexists(current) and _is_reparse(current):
            raise ValueError("reparse_point:" + current)


def _reject_reparse_ancestors(path):
    absolute = pathlib.Path(os.path.abspath(path))
    for candidate in reversed((absolute,) + tuple(absolute.parents)):
        value = os.fspath(candidate)
        if os.path.lexists(value) and _is_reparse(value):
            raise ValueError("reparse_point:" + value)


def _canonical_root(root):
    if not isinstance(root, str) or not root.strip():
        raise ValueError("invalid_root")
    root = os.path.abspath(root)
    if not os.path.isdir(root):
        raise ValueError("root_not_directory:" + root)
    _reject_reparse_ancestors(root)
    return root


def _canonical_relative(root, value, field):
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError("unsafe_path:" + field)
    raw = value.strip()
    if ntpath.isabs(raw) or posixpath.isabs(raw) or ntpath.splitdrive(raw)[0]:
        raise ValueError("unsafe_path:" + field + ":" + raw)
    normalized_separators = raw.replace("\\", "/")
    raw_parts = normalized_separators.split("/")
    if any(part in {".", ".."} for part in raw_parts) or any(":" in part for part in raw_parts):
        raise ValueError("unsafe_path:" + field + ":" + raw)
    relative = str(pathlib.PurePosixPath(normalized_separators))
    if relative in {"", "."} or relative.startswith("../"):
        raise ValueError("unsafe_path:" + field + ":" + raw)
    absolute = os.path.abspath(os.path.join(root, *relative.split("/")))
    try:
        inside = os.path.commonpath([root, absolute]) == root
    except ValueError:
        inside = False
    if not inside:
        raise ValueError("unsafe_path:" + field + ":" + raw)
    _reject_reparse_chain(root, absolute)
    return relative, absolute


def _hash_regular_file(path):
    if not os.path.lexists(path):
        return None
    if _is_reparse(path):
        raise ValueError("reparse_point:" + path)
    info = os.lstat(path)
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("not_regular_file:" + path)
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _validate_declared_hash(value, field):
    if value is not None and (not isinstance(value, str) or not _SHA256.fullmatch(value)):
        raise ValueError("invalid_sha256:" + field)


def _validate_manifest_operations(manifest, applied=False):
    operations = manifest.get("operations") if isinstance(manifest, dict) else None
    if not isinstance(operations, list) or not operations:
        raise ValueError("operations_required")
    for operation in operations:
        if not isinstance(operation, dict):
            raise ValueError("malformed_operation")
        operation_id = operation.get("operation_id")
        if not isinstance(operation_id, str) or not _OPERATION_ID.fullmatch(operation_id):
            raise ValueError("invalid_operation_id")
        kind = operation.get("type")
        if kind not in SUPPORTED_OPERATIONS:
            raise ValueError("unsupported_operation:" + str(kind))
        required = {"operation_id", "type", "source", "target", "expected_sha256", "target_expected_sha256"}
        if not required.issubset(operation):
            raise ValueError("malformed_operation:" + operation_id)
        if not isinstance(operation.get("target"), str) or not operation["target"]:
            raise ValueError("malformed_operation:" + operation_id)
        source = operation.get("source")
        expected = operation.get("expected_sha256")
        target_expected = operation.get("target_expected_sha256")
        _validate_declared_hash(expected, "expected_sha256")
        _validate_declared_hash(target_expected, "target_expected_sha256")
        if kind == "create":
            if source is not None or expected is not None:
                raise ValueError("malformed_operation:" + operation_id)
        elif not isinstance(source, str) or not source or expected is None:
            raise ValueError("malformed_operation:" + operation_id)
        if kind == "edit" and source != operation["target"]:
            raise ValueError("malformed_operation:" + operation_id)
        if kind == "restore" and source == operation["target"]:
            raise ValueError("malformed_operation:" + operation_id)
        if kind in {"create", "edit"}:
            content = operation.get("content")
            content_hash = operation.get("content_sha256")
            _validate_declared_hash(content_hash, "content_sha256")
            if not isinstance(content, str) or _sha256_bytes(content.encode("utf-8")) != content_hash:
                raise ValueError("malformed_operation:" + operation_id)
        elif kind == "restore":
            content_hash = operation.get("content_sha256")
            _validate_declared_hash(content_hash, "content_sha256")
            if content_hash != expected or "content" in operation:
                raise ValueError("malformed_operation:" + operation_id)
        elif "content" in operation or "content_sha256" in operation:
            raise ValueError("malformed_operation:" + operation_id)
        if applied:
            _validate_declared_hash(operation.get("post_sha256"), "post_sha256")
            if "post_sha256" not in operation or "backup_file" not in operation:
                raise ValueError("malformed_operation:" + operation_id)
            if operation.get("backup_file") is not None and not isinstance(operation["backup_file"], str):
                raise ValueError("malformed_operation:" + operation_id)


def _require_content(operation):
    content = operation.get("content")
    if not isinstance(content, str):
        raise ValueError("content_required:" + str(operation.get("operation_id", "")))
    return content


def _operation_paths(root, operation):
    kind = operation["type"]
    source_relative = operation.get("source")
    if kind == "create":
        if source_relative not in {None, ""}:
            raise ValueError("create_source_must_be_empty:" + operation["operation_id"])
        source = None
        source_path = None
    else:
        source, source_path = _canonical_relative(root, source_relative, "source")
    target, target_path = _canonical_relative(root, operation.get("target"), "target")
    return source, source_path, target, target_path


def _build_operation(root, original):
    if not isinstance(original, dict):
        raise ValueError("invalid_operation")
    operation_id = original.get("operation_id")
    if not isinstance(operation_id, str) or not _OPERATION_ID.fullmatch(operation_id):
        raise ValueError("invalid_operation_id")
    kind = original.get("type")
    if kind not in SUPPORTED_OPERATIONS:
        raise ValueError("unsupported_operation:" + str(kind))
    source, source_path, target, target_path = _operation_paths(root, original)

    source_hash = _hash_regular_file(source_path) if source_path else None
    target_hash = _hash_regular_file(target_path)
    if kind != "create" and source_hash is None:
        raise ValueError("source_not_found:" + operation_id)
    if kind in {"create", "move"} and target_hash is not None:
        raise ValueError("target_exists:" + operation_id)
    if kind == "edit" and source != target:
        raise ValueError("edit_requires_same_path:" + operation_id)
    if kind == "restore" and source == target:
        raise ValueError("restore_requires_distinct_paths:" + operation_id)

    declared_expected = original.get("expected_sha256")
    _validate_declared_hash(declared_expected, "expected_sha256")
    if declared_expected is not None and declared_expected != source_hash:
        raise ValueError("expected_sha256_mismatch:" + operation_id)

    built = {
        "operation_id": operation_id,
        "type": kind,
        "source": source,
        "target": target,
        "expected_sha256": source_hash,
        "target_expected_sha256": target_hash,
    }
    if kind in {"create", "edit"}:
        content = _require_content(original)
        content_hash = _sha256_bytes(content.encode("utf-8"))
        declared_content = original.get("content_sha256")
        _validate_declared_hash(declared_content, "content_sha256")
        if declared_content is not None and declared_content != content_hash:
            raise ValueError("content_sha256_mismatch:" + operation_id)
        built["content"] = content
        built["content_sha256"] = content_hash
    elif kind == "restore":
        built["content_sha256"] = source_hash
    elif "content" in original or "content_sha256" in original:
        raise ValueError("content_not_supported:" + operation_id)
    return built


def _ensure_disjoint(operations):
    owners = {}
    for operation in operations:
        paths = {operation["target"]}
        if operation["source"] is not None:
            paths.add(operation["source"])
        for path in paths:
            previous = owners.get(path)
            if previous is not None and previous != operation["operation_id"]:
                raise ValueError("overlapping_operations:" + path)
            owners[path] = operation["operation_id"]


def _manifest_payload(manifest):
    payload = copy.deepcopy(manifest)
    payload.pop("manifest_id", None)
    payload.pop("applied_digest", None)
    payload.pop("applied_hmac_sha256", None)
    payload.pop("backup_root", None)
    for operation in payload.get("operations", []):
        for key in _RUNTIME_OPERATION_KEYS:
            operation.pop(key, None)
    audit = payload.get("audit")
    if isinstance(audit, list):
        payload["audit"] = audit[:1]
    return payload


def _validate_manifest_id(manifest):
    if not isinstance(manifest, dict):
        raise ValueError("invalid_manifest")
    manifest_id = manifest.get("manifest_id")
    if not isinstance(manifest_id, str) or not _SHA256.fullmatch(manifest_id):
        raise ValueError("invalid_manifest_id")
    if _sha256_json(_manifest_payload(manifest)) != manifest_id:
        raise ValueError("manifest_digest_mismatch")


def _validate_applied_digest(manifest):
    digest = manifest.get("applied_digest")
    if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
        raise ValueError("missing_applied_digest")
    payload = copy.deepcopy(manifest)
    payload.pop("applied_digest", None)
    payload.pop("applied_hmac_sha256", None)
    if _sha256_json(payload) != digest:
        raise ValueError("applied_digest_mismatch")


def _hmac_json(key, value):
    return hmac.new(key, _canonical_json(value).encode("utf-8"), hashlib.sha256).hexdigest()


def _validate_applied_hmac(key, manifest):
    signature = manifest.get("applied_hmac_sha256")
    if not isinstance(signature, str) or not _SHA256.fullmatch(signature):
        raise ValueError("missing_applied_hmac")
    payload = copy.deepcopy(manifest)
    payload.pop("applied_hmac_sha256", None)
    expected = _hmac_json(key, payload)
    if not hmac.compare_digest(signature, expected):
        raise ValueError("applied_hmac_mismatch")


def build_manifest(
    root: str,
    operations: list[dict],
    policy_version: int,
    quadrant: str,
    confidence: float,
) -> dict:
    """Validate and return a JSON-serializable, content-addressed proposal."""
    root = _canonical_root(root)
    if isinstance(policy_version, bool) or not isinstance(policy_version, int) or policy_version < 1:
        raise ValueError("invalid_policy_version")
    if not isinstance(quadrant, str) or not quadrant.strip():
        raise ValueError("invalid_quadrant")
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not 0 <= confidence <= 1:
        raise ValueError("invalid_confidence")
    if not isinstance(operations, list) or not operations:
        raise ValueError("operations_required")
    current_policy = governance_policy.load_policy(root)

    built_operations = [_build_operation(root, operation) for operation in operations]
    identifiers = [operation["operation_id"] for operation in built_operations]
    if len(identifiers) != len(set(identifiers)):
        raise ValueError("duplicate_operation_id")
    built_operations.sort(key=lambda operation: operation["operation_id"])
    _ensure_disjoint(built_operations)
    created = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
    manifest = {
        "created": created,
        "policy_digest": governance_policy.policy_digest(current_policy),
        "quadrant": quadrant.strip(),
        "confidence": float(confidence),
        "operations": built_operations,
        "preflight": {
            "status": "passed",
            "policy_version": policy_version,
            "root": os.path.normcase(root),
            "operation_order": [operation["operation_id"] for operation in built_operations],
        },
        "audit": [{"event": "proposed", "created": created}],
    }
    manifest["manifest_id"] = _sha256_json(manifest)
    return _json_copy(manifest)


def _resolve_manifest_operation(root, operation):
    source, source_path, target, target_path = _operation_paths(root, operation)
    if source != operation.get("source") or target != operation.get("target"):
        raise ValueError("noncanonical_manifest_path:" + operation["operation_id"])
    return source_path, target_path


def _preflight_apply(root, manifest):
    _validate_manifest_operations(manifest, applied=False)
    _validate_manifest_id(manifest)
    if manifest.get("preflight", {}).get("root") != os.path.normcase(root):
        raise ValueError("manifest_root_mismatch")
    operations = manifest.get("operations")
    if not isinstance(operations, list) or not operations:
        raise ValueError("operations_required")
    identifiers = [operation.get("operation_id") for operation in operations]
    if identifiers != sorted(identifiers) or identifiers != manifest.get("preflight", {}).get("operation_order"):
        raise ValueError("nondeterministic_operation_order")
    _ensure_disjoint(operations)
    resolved = []
    for operation in operations:
        if operation.get("type") not in SUPPORTED_OPERATIONS:
            raise ValueError("unsupported_operation:" + str(operation.get("type")))
        source_path, target_path = _resolve_manifest_operation(root, operation)
        source_hash = _hash_regular_file(source_path) if source_path else None
        if source_hash != operation.get("expected_sha256"):
            raise ValueError("source_drift:" + operation["operation_id"])
        target_hash = _hash_regular_file(target_path)
        if target_hash != operation.get("target_expected_sha256"):
            raise ValueError("target_drift:" + operation["operation_id"])
        if operation["type"] in {"create", "move"} and target_hash is not None:
            raise ValueError("target_drift:" + operation["operation_id"])
        if operation["type"] in {"create", "edit"}:
            content = operation.get("content")
            if not isinstance(content, str) or _sha256_bytes(content.encode("utf-8")) != operation.get("content_sha256"):
                raise ValueError("content_drift:" + operation["operation_id"])
        if operation["type"] == "restore" and source_hash != operation.get("content_sha256"):
            raise ValueError("content_drift:" + operation["operation_id"])
        resolved.append((operation, source_path, target_path))
    return resolved


def _assert_live_state(operation, source_path, target_path):
    if source_path and source_path != target_path:
        source_hash = _hash_regular_file(source_path)
        if source_hash != operation.get("expected_sha256"):
            raise ValueError("source_drift:" + operation["operation_id"])
    target_hash = _hash_regular_file(target_path)
    if target_hash != operation.get("target_expected_sha256"):
        raise ValueError("target_drift:" + operation["operation_id"])
    if source_path == target_path and target_hash != operation.get("expected_sha256"):
        raise ValueError("source_drift:" + operation["operation_id"])


def _canonical_backup(root, backup_root, must_exist):
    if not isinstance(backup_root, str) or not backup_root.strip():
        raise ValueError("invalid_backup_root")
    backup = os.path.abspath(backup_root)
    if os.path.normcase(os.path.dirname(backup)) != os.path.normcase(os.path.dirname(root)) or os.path.normcase(backup) == os.path.normcase(root):
        raise ValueError("backup_not_sibling")
    if must_exist:
        if not os.path.isdir(backup):
            raise ValueError("backup_not_found")
        if _is_reparse(backup):
            raise ValueError("reparse_point:" + backup)
    elif os.path.lexists(backup):
        raise ValueError("backup_already_exists")
    return backup


def _ensure_safe_parent(root, path):
    parent = os.path.dirname(path)
    os.makedirs(parent, exist_ok=True)
    _reject_reparse_chain(root, parent)


def _atomic_write_bytes(path, content, safety_root):
    _ensure_safe_parent(safety_root, path)
    parent = os.path.dirname(path)
    descriptor, temporary = tempfile.mkstemp(prefix=".transaction-", dir=parent)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        _reject_reparse_chain(safety_root, path)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def _stage_bytes(target, content, safety_root):
    _ensure_safe_parent(safety_root, target)
    descriptor, staged = tempfile.mkstemp(prefix=".transaction-stage-", dir=os.path.dirname(target))
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        return staged
    except BaseException:
        try:
            os.unlink(staged)
        except FileNotFoundError:
            pass
        raise


def _link_noclobber(source, target, safety_root, error):
    _reject_reparse_chain(safety_root, target)
    if os.path.lexists(target):
        raise ValueError(error)
    try:
        os.link(source, target, follow_symlinks=False)
    except OSError as exc:
        if exc.errno in {errno.EEXIST, errno.EACCES, errno.EPERM} and os.path.lexists(target):
            raise ValueError(error) from exc
        raise ValueError("noclobber_install_failed:" + str(exc.errno)) from exc


def _install_bytes_noclobber(target, content, safety_root, error):
    staged = _stage_bytes(target, content, safety_root)
    try:
        _link_noclobber(staged, target, safety_root, error)
    finally:
        try:
            os.unlink(staged)
        except FileNotFoundError:
            pass


def _claim_existing(target, safety_root, missing_error):
    _reject_reparse_chain(safety_root, target)
    claim_dir = tempfile.mkdtemp(prefix=".transaction-claim-", dir=os.path.dirname(target))
    claim = os.path.join(claim_dir, "claimed.bin")
    try:
        os.replace(target, claim)
    except FileNotFoundError as exc:
        os.rmdir(claim_dir)
        raise ValueError(missing_error) from exc
    except BaseException:
        try:
            os.rmdir(claim_dir)
        except OSError:
            pass
        raise
    return claim


def _discard_claim(claim):
    os.unlink(claim)
    os.rmdir(os.path.dirname(claim))


def _restore_claim_noclobber(claim, target, safety_root, error):
    _link_noclobber(claim, target, safety_root, error)
    _discard_claim(claim)


def _claim_verified(target, expected_hash, safety_root, drift_error):
    claim = _claim_existing(target, safety_root, drift_error)
    try:
        actual_hash = _hash_regular_file(claim)
    except ValueError:
        if not os.path.lexists(target):
            _restore_claim_noclobber(claim, target, safety_root, drift_error)
        raise ValueError(drift_error)
    if actual_hash != expected_hash:
        if not os.path.lexists(target):
            _restore_claim_noclobber(claim, target, safety_root, drift_error)
        raise ValueError(drift_error)
    return claim


def _replace_bytes_claimed(target, expected_hash, content, safety_root, drift_error):
    claim = _claim_verified(target, expected_hash, safety_root, drift_error)
    try:
        _install_bytes_noclobber(target, content, safety_root, drift_error)
    except BaseException:
        if not os.path.lexists(target):
            _restore_claim_noclobber(claim, target, safety_root, drift_error)
        raise
    _discard_claim(claim)


def _remove_claimed(target, expected_hash, safety_root, drift_error):
    claim = _claim_verified(target, expected_hash, safety_root, drift_error)
    if os.path.lexists(target):
        raise ValueError(drift_error)
    _discard_claim(claim)


def _move_claimed(source, target, expected_hash, safety_root, operation_id):
    _ensure_safe_parent(safety_root, target)
    claim = _claim_verified(source, expected_hash, safety_root, "source_drift:" + operation_id)
    try:
        _link_noclobber(claim, target, safety_root, "target_drift:" + operation_id)
    except BaseException:
        if not os.path.lexists(source):
            _restore_claim_noclobber(claim, source, safety_root, "source_drift:" + operation_id)
        raise
    _discard_claim(claim)


def _rollback_move_claimed(source, target, post_hash, content, safety_root, operation_id):
    error = "rollback_refused:post_image_drift:" + operation_id
    claim = _claim_verified(target, post_hash, safety_root, error)
    try:
        _install_bytes_noclobber(
            source,
            content,
            safety_root,
            "rollback_refused:source_reappeared:" + operation_id,
        )
    except BaseException:
        if not os.path.lexists(target):
            _restore_claim_noclobber(claim, target, safety_root, error)
        raise
    if os.path.lexists(target):
        raise ValueError("rollback_refused:late_target_drift:" + operation_id)
    _discard_claim(claim)


def _atomic_write_json(path, value, safety_root):
    content = (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
    _atomic_write_bytes(path, content, safety_root)


def _append_audit(backup, event):
    path = os.path.join(backup, "audit.jsonl")
    _reject_reparse_chain(backup, path)
    if os.path.lexists(path) and _is_reparse(path):
        raise ValueError("reparse_point:" + path)
    line = (_canonical_json(event) + "\n").encode("utf-8")
    flags = os.O_APPEND | os.O_CREAT | os.O_WRONLY
    flags |= getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags, 0o600)
    try:
        os.write(descriptor, line)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _read_bytes(path):
    if _is_reparse(path):
        raise ValueError("reparse_point:" + path)
    with open(path, "rb") as handle:
        return handle.read()


def _read_json_file(path):
    if _is_reparse(path):
        raise ValueError("reparse_point:" + path)
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("invalid_backup_manifest:" + os.path.basename(path)) from exc


def _transaction_state_dir(root=None, forbidden_paths=None):
    configured = os.environ.get("OBSIDIAN_SUITE_STATE_DIR", "").strip()
    state_dir = configured or os.path.join(os.path.expanduser("~"), ".config", "obsidian-suite")
    state_dir = os.path.abspath(state_dir)
    _reject_reparse_ancestors(state_dir)
    canonical_state = os.path.normcase(os.path.realpath(state_dir))
    if root is not None:
        canonical_root = os.path.normcase(os.path.realpath(os.path.abspath(root)))
        try:
            inside_root = os.path.commonpath([canonical_root, canonical_state]) == canonical_root
        except ValueError:
            inside_root = False
        if inside_root:
            raise ValueError("unsafe_state_dir:inside_transaction_root")
    for forbidden_path in forbidden_paths or ():
        canonical_forbidden = os.path.normcase(
            os.path.realpath(os.path.abspath(forbidden_path))
        )
        try:
            inside_forbidden = (
                os.path.commonpath([canonical_forbidden, canonical_state])
                == canonical_forbidden
            )
        except ValueError:
            inside_forbidden = False
        if inside_forbidden:
            raise ValueError("unsafe_state_dir:inside_backup")
    os.makedirs(state_dir, mode=0o700, exist_ok=True)
    _reject_reparse_ancestors(state_dir)
    try:
        os.chmod(state_dir, 0o700)
    except OSError:
        pass
    return state_dir


def _key_path(root=None, forbidden_paths=None):
    return os.path.join(
        _transaction_state_dir(root, forbidden_paths=forbidden_paths),
        "transaction-hmac.key",
    )


def _read_key(path):
    if _is_reparse(path):
        raise ValueError("untrusted_backup:key_reparse_point")
    try:
        with open(path, "rb") as handle:
            key = handle.read(33)
    except OSError as exc:
        raise ValueError("untrusted_backup:key_unavailable") from exc
    if len(key) != 32:
        raise ValueError("untrusted_backup:invalid_key")
    return key


def _load_or_create_key(root=None, forbidden_paths=None):
    path = _key_path(root, forbidden_paths=forbidden_paths)
    if os.path.lexists(path):
        return _read_key(path)
    key = secrets.token_bytes(32)
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
    try:
        descriptor = os.open(path, flags, 0o600)
    except FileExistsError:
        return _read_key(path)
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


def _registry_path(root, forbidden_paths=None):
    identity = _sha256_bytes(os.path.normcase(root).encode("utf-8"))[:16]
    return os.path.join(
        _transaction_state_dir(root, forbidden_paths=forbidden_paths),
        "transactions-" + identity + ".jsonl",
    )


def _binding_payload(root, backup, manifest_id, token, created):
    return {
        "version": 2,
        "root": os.path.normcase(root),
        "backup": os.path.normcase(backup),
        "manifest_id": manifest_id,
        "token": token,
        "created": created,
    }


def _validate_binding(marker, key, root=None, backup=None):
    expected_keys = {"version", "root", "backup", "manifest_id", "token", "created", "hmac_sha256"}
    if not isinstance(marker, dict) or set(marker) != expected_keys:
        raise ValueError("untrusted_backup:invalid_marker")
    payload = {key_name: marker[key_name] for key_name in marker if key_name != "hmac_sha256"}
    signature = marker.get("hmac_sha256")
    if (
        marker.get("version") != 2
        or not isinstance(marker.get("manifest_id"), str)
        or not _SHA256.fullmatch(marker["manifest_id"])
        or not isinstance(marker.get("token"), str)
        or not _SHA256.fullmatch(marker["token"])
        or not isinstance(marker.get("created"), str)
        or not isinstance(signature, str)
        or not _SHA256.fullmatch(signature)
        or not hmac.compare_digest(signature, _hmac_json(key, payload))
    ):
        raise ValueError("untrusted_backup:binding_hmac_mismatch")
    if root is not None and marker.get("root") != os.path.normcase(root):
        raise ValueError("untrusted_backup:root_binding_mismatch")
    if backup is not None and marker.get("backup") != os.path.normcase(backup):
        raise ValueError("untrusted_backup:backup_binding_mismatch")


def _read_registry(root, key, forbidden_paths=None):
    path = _registry_path(root, forbidden_paths=forbidden_paths)
    if not os.path.isfile(path) or _is_reparse(path):
        raise ValueError("untrusted_backup:missing_registry")
    entries = []
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    entry = json.loads(line)
                    if not isinstance(entry, dict):
                        raise ValueError
                    event_type = entry.get("event")
                    if event_type == "registered":
                        _validate_binding(entry.get("binding"), key, root=root)
                    elif event_type not in {"completed", "rolled_back"}:
                        raise ValueError
                    entries.append(entry)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        if isinstance(exc, ValueError) and str(exc).startswith("untrusted_backup:"):
            raise
        raise ValueError("untrusted_backup:invalid_registry") from exc
    return entries


def _append_registry(root, key, event, forbidden_paths=None):
    path = _registry_path(root, forbidden_paths=forbidden_paths)
    if os.path.lexists(path) and _is_reparse(path):
        raise ValueError("untrusted_backup:registry_reparse_point")
    if os.path.lexists(path):
        _read_registry(root, key, forbidden_paths=forbidden_paths)
    line = (_canonical_json(event) + "\n").encode("utf-8")
    flags = os.O_APPEND | os.O_CREAT | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags, 0o600)
    try:
        os.write(descriptor, line)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _register_backup(root, backup, manifest_id, key):
    created = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
    payload = _binding_payload(root, backup, manifest_id, secrets.token_hex(32), created)
    marker = dict(payload)
    marker["hmac_sha256"] = _hmac_json(key, payload)
    _atomic_write_json(os.path.join(backup, "provenance.json"), marker, backup)
    _append_registry(
        root,
        key,
        {"event": "registered", "binding": marker},
        forbidden_paths=[backup],
    )
    return marker


def _validate_backup_provenance(root, backup, key):
    try:
        marker = _read_json_file(os.path.join(backup, "provenance.json"))
    except ValueError as exc:
        raise ValueError("untrusted_backup:missing_or_invalid_marker") from exc
    _validate_binding(marker, key, root=root, backup=backup)
    registered = any(
        entry.get("binding") == marker
        for entry in _read_registry(root, key, forbidden_paths=[backup])
    )
    if not registered:
        raise ValueError("untrusted_backup:not_registered")
    return marker


def complete_transaction(root: str, manifest_id: str) -> None:
    """Append a completed event to the vault transaction registry."""
    root = _canonical_root(root)
    key = _load_or_create_key(root)
    created = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
    _append_registry(
        root,
        key,
        {"event": "completed", "manifest_id": manifest_id, "created": created},
    )


def apply_manifest(root: str, manifest: dict, backup_root: str) -> dict:
    """Apply a proposal after a drift check and persist immutable recovery data."""
    root = _canonical_root(root)
    proposal = _json_copy(manifest)
    resolved = _preflight_apply(root, proposal)
    backup = _canonical_backup(root, backup_root, must_exist=False)
    key = _load_or_create_key(root, forbidden_paths=[backup])
    os.mkdir(backup)
    files_root = os.path.join(backup, "files")
    os.mkdir(files_root)
    _atomic_write_json(os.path.join(backup, "manifest.json"), proposal, backup)
    _register_backup(root, backup, proposal["manifest_id"], key)
    _append_audit(backup, {"event": "prepared", "manifest_id": proposal["manifest_id"]})

    applied = copy.deepcopy(proposal)
    try:
        for index, (operation, source_path, target_path) in enumerate(resolved):
            _assert_live_state(operation, source_path, target_path)
            backup_file = None
            preimage_path = source_path if operation["type"] in {"edit", "move"} else target_path
            preimage_hash = _hash_regular_file(preimage_path) if preimage_path else None
            if preimage_hash is not None:
                backup_name = f"{index:04d}.bin"
                backup_path = os.path.join(files_root, backup_name)
                _atomic_write_bytes(backup_path, _read_bytes(preimage_path), backup)
                if _hash_regular_file(backup_path) != preimage_hash:
                    raise ValueError("backup_hash_mismatch:" + operation["operation_id"])
                backup_file = "files/" + backup_name
            applied_operation = applied["operations"][index]
            applied_operation["backup_file"] = backup_file
            _append_audit(backup, {"event": "operation_started", "operation_id": operation["operation_id"]})

            _assert_live_state(operation, source_path, target_path)
            _reject_reparse_chain(root, target_path)
            if operation["type"] == "create":
                _install_bytes_noclobber(
                    target_path,
                    operation["content"].encode("utf-8"),
                    root,
                    "target_drift:" + operation["operation_id"],
                )
            elif operation["type"] == "edit":
                _replace_bytes_claimed(
                    target_path,
                    operation["target_expected_sha256"],
                    operation["content"].encode("utf-8"),
                    root,
                    "target_drift:" + operation["operation_id"],
                )
            elif operation["type"] == "move":
                _move_claimed(
                    source_path,
                    target_path,
                    operation["expected_sha256"],
                    root,
                    operation["operation_id"],
                )
            else:
                source_content = _read_bytes(source_path)
                if _sha256_bytes(source_content) != operation["expected_sha256"]:
                    raise ValueError("source_drift:" + operation["operation_id"])
                _assert_live_state(operation, source_path, target_path)
                if operation["target_expected_sha256"] is None:
                    _install_bytes_noclobber(
                        target_path,
                        source_content,
                        root,
                        "target_drift:" + operation["operation_id"],
                    )
                else:
                    _replace_bytes_claimed(
                        target_path,
                        operation["target_expected_sha256"],
                        source_content,
                        root,
                        "target_drift:" + operation["operation_id"],
                    )

            post_hash = _hash_regular_file(target_path)
            if post_hash != operation.get("content_sha256", operation.get("expected_sha256")):
                raise ValueError("post_image_mismatch:" + operation["operation_id"])
            applied_operation["post_sha256"] = post_hash
            _append_audit(
                backup,
                {"event": "operation_applied", "operation_id": operation["operation_id"], "post_sha256": post_hash},
            )
    except BaseException as exc:
        _append_audit(backup, {"event": "apply_failed", "error": type(exc).__name__})
        raise

    applied_at = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
    applied["audit"].append({"event": "applied", "created": applied_at})
    applied["backup_root"] = os.path.normcase(backup)
    applied["applied_digest"] = _sha256_json(applied)
    applied["applied_hmac_sha256"] = _hmac_json(key, applied)
    _atomic_write_json(os.path.join(backup, "applied.json"), applied, backup)
    _append_audit(backup, {"event": "applied", "manifest_id": proposal["manifest_id"]})
    return _json_copy(applied)


def verify_manifest(root: str, manifest: dict) -> dict:
    """Return a structured, non-mutating post-image verification result."""
    root = _canonical_root(root)
    candidate = _json_copy(manifest)
    errors = []
    checked = []
    try:
        key = _load_or_create_key(root)
        _validate_applied_hmac(key, candidate)
        _validate_manifest_operations(candidate, applied=True)
        _validate_manifest_id(candidate)
        _validate_applied_digest(candidate)
        if candidate.get("preflight", {}).get("root") != os.path.normcase(root):
            raise ValueError("manifest_root_mismatch")
    except ValueError as exc:
        return {"ok": False, "manifest_id": candidate.get("manifest_id"), "errors": [str(exc)], "checked": checked}

    for operation in candidate.get("operations", []):
        operation_id = operation.get("operation_id", "")
        try:
            source_path, target_path = _resolve_manifest_operation(root, operation)
            actual = _hash_regular_file(target_path)
            if actual != operation.get("post_sha256"):
                errors.append("post_image_drift:" + operation_id)
            elif operation.get("type") == "move" and os.path.lexists(source_path):
                errors.append("source_reappeared:" + operation_id)
            checked.append({"operation_id": operation_id, "actual_sha256": actual})
        except ValueError as exc:
            errors.append(str(exc))
    return {"ok": not errors, "manifest_id": candidate.get("manifest_id"), "errors": errors, "checked": checked}


def _backup_path(backup, operation):
    relative = operation.get("backup_file")
    if relative is None:
        return None
    if not isinstance(relative, str) or not re.fullmatch(r"files/[0-9]{4}\.bin", relative):
        raise ValueError("invalid_backup_reference:" + operation["operation_id"])
    path = os.path.abspath(os.path.join(backup, *relative.split("/")))
    if os.path.commonpath([backup, path]) != backup:
        raise ValueError("invalid_backup_reference:" + operation["operation_id"])
    _reject_reparse_chain(backup, path)
    if not os.path.isfile(path) or _is_reparse(path):
        raise ValueError("backup_not_found:" + operation["operation_id"])
    return path


def _verified_backup_bytes(backup, operation, expected_hash):
    path = _backup_path(backup, operation)
    if path is None:
        raise ValueError("backup_not_found:" + operation["operation_id"])
    content = _read_bytes(path)
    if _sha256_bytes(content) != expected_hash:
        raise ValueError("backup_drift:" + operation["operation_id"])
    return content


def _infer_partial_operations(root, backup, proposal):
    """Identify completed operations after an interrupted apply, or refuse."""
    resolved = []
    saw_uncompleted = False
    for index, original in enumerate(proposal["operations"]):
        operation = copy.deepcopy(original)
        source_path, target_path = _resolve_manifest_operation(root, operation)
        source_hash = _hash_regular_file(source_path) if source_path else None
        target_hash = _hash_regular_file(target_path)
        kind = operation["type"]
        pre_target = operation.get("target_expected_sha256")
        post_target = operation.get("content_sha256", operation.get("expected_sha256"))

        if kind == "create":
            is_preimage = target_hash is None
            is_postimage = target_hash == post_target
        elif kind == "edit":
            is_preimage = target_hash == pre_target
            is_postimage = target_hash == post_target
        elif kind == "move":
            is_preimage = source_hash == operation["expected_sha256"] and target_hash is None
            is_postimage = source_hash is None and target_hash == post_target
        else:
            if source_hash != operation["expected_sha256"]:
                raise ValueError("rollback_refused:source_drift:" + operation["operation_id"])
            is_preimage = target_hash == pre_target
            is_postimage = target_hash == post_target

        if is_preimage:
            saw_uncompleted = True
            continue
        if not is_postimage:
            raise ValueError("rollback_refused:ambiguous_partial_state:" + operation["operation_id"])
        if saw_uncompleted:
            raise ValueError("rollback_refused:ambiguous_partial_state:" + operation["operation_id"])
        expected_backup_hash = (
            operation.get("expected_sha256")
            if kind in {"edit", "move"}
            else operation.get("target_expected_sha256")
        )
        operation["backup_file"] = "files/" + f"{index:04d}.bin" if expected_backup_hash is not None else None
        operation["post_sha256"] = post_target
        resolved.append((operation, source_path, target_path, None))
    return resolved


def rollback_manifest(root: str, backup_root: str) -> dict:
    """Restore only the immutable backup at ``backup_root`` after drift checks."""
    root = _canonical_root(root)
    backup = _canonical_backup(root, backup_root, must_exist=True)
    key = _load_or_create_key(root, forbidden_paths=[backup])
    provenance = _validate_backup_provenance(root, backup, key)
    if os.path.lexists(os.path.join(backup, "rolled-back.json")):
        raise ValueError("rollback_refused:already_rolled_back")
    proposal = _read_json_file(os.path.join(backup, "manifest.json"))
    if proposal.get("manifest_id") != provenance.get("manifest_id"):
        raise ValueError("untrusted_backup:manifest_binding_mismatch")
    _validate_manifest_operations(proposal, applied=False)
    _validate_manifest_id(proposal)
    if proposal.get("preflight", {}).get("root") != os.path.normcase(root):
        raise ValueError("manifest_root_mismatch")
    applied_path = os.path.join(backup, "applied.json")
    partial_apply = not os.path.lexists(applied_path)
    if partial_apply:
        applied = proposal
        resolved = _infer_partial_operations(root, backup, proposal)
    else:
        applied = _read_json_file(applied_path)
        _validate_applied_hmac(key, applied)
        _validate_manifest_operations(applied, applied=True)
        _validate_manifest_id(applied)
        _validate_applied_digest(applied)
        if proposal.get("manifest_id") != applied.get("manifest_id"):
            raise ValueError("backup_manifest_mismatch")
        verification = verify_manifest(root, applied)
        if not verification["ok"]:
            raise ValueError("rollback_refused:" + verification["errors"][0])
        resolved = []
        for operation in applied["operations"]:
            source_path, target_path = _resolve_manifest_operation(root, operation)
            resolved.append((operation, source_path, target_path, None))

    checked = []
    for operation, source_path, target_path, _ in resolved:
        backup_path = _backup_path(backup, operation)
        expected_backup_hash = (
            operation.get("expected_sha256")
            if operation["type"] in {"edit", "move"}
            else operation.get("target_expected_sha256")
        )
        if expected_backup_hash is None:
            if backup_path is not None:
                raise ValueError("unexpected_backup:" + operation["operation_id"])
        elif backup_path is None or _hash_regular_file(backup_path) != expected_backup_hash:
            raise ValueError("backup_drift:" + operation["operation_id"])
        if operation["type"] == "move" and os.path.lexists(source_path):
            raise ValueError("rollback_refused:source_reappeared:" + operation["operation_id"])
        checked.append((operation, source_path, target_path, backup_path))
    resolved = checked

    for operation, source_path, target_path, backup_path in reversed(resolved):
        operation_id = operation["operation_id"]
        post_hash = operation["post_sha256"]
        if operation["type"] == "create":
            _remove_claimed(
                target_path,
                post_hash,
                root,
                "rollback_refused:post_image_drift:" + operation_id,
            )
        elif operation["type"] == "edit":
            content = _verified_backup_bytes(backup, operation, operation["expected_sha256"])
            _replace_bytes_claimed(
                target_path,
                post_hash,
                content,
                root,
                "rollback_refused:post_image_drift:" + operation_id,
            )
        elif operation["type"] == "move":
            content = _verified_backup_bytes(backup, operation, operation["expected_sha256"])
            _rollback_move_claimed(source_path, target_path, post_hash, content, root, operation_id)
        elif backup_path is None:
            _remove_claimed(
                target_path,
                post_hash,
                root,
                "rollback_refused:post_image_drift:" + operation_id,
            )
        else:
            content = _verified_backup_bytes(backup, operation, operation["target_expected_sha256"])
            _replace_bytes_claimed(
                target_path,
                post_hash,
                content,
                root,
                "rollback_refused:post_image_drift:" + operation_id,
            )
        _append_audit(backup, {"event": "operation_rolled_back", "operation_id": operation["operation_id"]})

    for operation, source_path, target_path, _ in resolved:
        if operation["type"] == "create" and os.path.lexists(target_path):
            raise ValueError("rollback_verify_failed:" + operation["operation_id"])
        if operation["type"] == "edit" and _hash_regular_file(target_path) != operation["expected_sha256"]:
            raise ValueError("rollback_verify_failed:" + operation["operation_id"])
        if operation["type"] == "move":
            if _hash_regular_file(source_path) != operation["expected_sha256"] or os.path.lexists(target_path):
                raise ValueError("rollback_verify_failed:" + operation["operation_id"])
        if operation["type"] == "restore" and _hash_regular_file(target_path) != operation["target_expected_sha256"]:
            raise ValueError("rollback_verify_failed:" + operation["operation_id"])

    rolled_back_at = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
    result = {"status": "rolled_back", "manifest_id": applied["manifest_id"], "created": rolled_back_at}
    if partial_apply:
        result["recovered_from"] = "partial_apply"
    _atomic_write_json(os.path.join(backup, "rolled-back.json"), result, backup)
    _append_audit(backup, {"event": "rolled_back", "manifest_id": applied["manifest_id"]})
    return result
