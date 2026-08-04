"""Load and validate the versioned vault governance policy contract."""

import hashlib
import json
import os
import re
from copy import deepcopy
from dataclasses import dataclass


TOP_LEVEL_KEYS = {
    "policy_version",
    "source_documents",
    "frontmatter",
    "routing",
    "freshness",
    "supersession",
    "exceptions",
    "capabilities",
}
ROUTING_KEYS = {"roots", "rules", "pending_review", "archive", "confidence_threshold", "unknown_owner"}
SOURCE_DOCUMENT_PATH_RE = re.compile(r"^[A-Za-z0-9._/-]+$")
POLICY_CONTRACT_ID = "obsidian-suite.vault"

REQUIRED_TOP_LEVEL_KEYS = TOP_LEVEL_KEYS

REQUIRED_POLICY_PATHS = (
    ("policy_version",),
    ("source_documents",),
    ("frontmatter",),
    ("frontmatter", "required"),
    ("frontmatter", "okm"),
    ("frontmatter", "status"),
    ("frontmatter", "kind"),
    ("frontmatter", "title_max_chars"),
    ("frontmatter", "tags_min"),
    ("frontmatter", "tags_max"),
    ("frontmatter", "archive_class"),
    ("routing",),
    ("routing", "roots"),
    ("routing", "rules"),
    ("routing", "pending_review"),
    ("routing", "archive"),
    ("routing", "confidence_threshold"),
    ("routing", "unknown_owner"),
    ("freshness",),
    ("freshness", "windows_days"),
    ("freshness", "dated_kinds"),
    ("freshness", "requires_valid_until"),
    ("supersession",),
    ("supersession", "new_link_field"),
    ("supersession", "old_link_field"),
    ("supersession", "archived_status"),
    ("exceptions",),
    ("exceptions", "paths"),
    ("exceptions", "operational_kinds"),
    ("capabilities",),
    ("capabilities", "writing"),
    ("capabilities", "lifecycle"),
    ("capabilities", "link"),
    ("capabilities", "rollback"),
)


def _plugin_root():
    return os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def _resolve_policy_path(vault_root):
    """Resolve the source policy, retaining direct-file support for callers."""
    path, _ = _policy_source(vault_root)
    return path


def _policy_source(vault_root):
    configured = os.environ.get("OBSIDIAN_POLICY_PATH", "").strip()
    if configured:
        return configured, "vault_policy"
    if vault_root and (os.path.isfile(vault_root) or vault_root.endswith((".yaml", ".yml", ".json"))):
        return vault_root, "vault_policy"
    if vault_root:
        owned = os.path.join(vault_root, "docs", "vault-policy.yaml")
        if os.path.isfile(owned):
            return owned, "vault_policy"
    return os.path.join(_plugin_root(), "docs", "vault-policy.yaml"), "bundled_fallback"


@dataclass(frozen=True)
class PolicyContract:
    policy: object
    source_path: object
    source_role: str
    policy_version: object
    policy_digest: object
    status: str
    errors: tuple
    warnings: tuple
    contract_id: str = POLICY_CONTRACT_ID


def load_policy(vault_root):
    """Return a JSON-compatible YAML policy using only the standard library.

    JSON is valid YAML, which keeps this contract executable on hook hosts that
    intentionally do not install a third-party YAML package.
    """
    policy, _ = load_policy_with_warnings(vault_root)
    return deepcopy(policy)


def load_policy_with_warnings(vault_root):
    """Return ``(policy, warnings)`` so normal hook callers can report drift."""
    path = _resolve_policy_path(vault_root)
    if not os.path.isfile(path):
        raise ValueError("policy_path_not_found:" + path)
    try:
        with open(path, encoding="utf-8") as handle:
            policy = json.load(handle)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("malformed_policy:" + path) from exc
    errors, warnings = validate_policy_report(policy, strict=False)
    if errors:
        raise ValueError(",".join(errors))
    return deepcopy(policy), warnings


def load_policy_contract(context):
    """Load an auditable policy contract for a resolved Vault context.

    The bundled policy is useful for diagnostics and Inbox capture, but it is
    never reported as a formally ready Vault policy.  A Vault-owned policy
    must also have synchronized source projections with matching contract,
    version, and digest metadata.
    """
    root = getattr(context, "root_abs", None)
    source_path, source_role = _policy_source(root)
    if not root or not getattr(context, "exists", False):
        return PolicyContract(
            policy=None,
            source_path=None,
            source_role=None,
            policy_version=None,
            policy_digest=None,
            status="needs_setup",
            errors=tuple(
                getattr(context, "ambiguity", ()) or ("vault_not_found",)
            ),
            warnings=(),
        )
    if getattr(context, "ambiguity", ()) or not getattr(context, "is_reparse_free", False):
        return PolicyContract(
            policy=None,
            source_path=None,
            source_role=None,
            policy_version=None,
            policy_digest=None,
            status="policy_invalid",
            errors=tuple(
                getattr(context, "ambiguity", ()) or ("unsafe_vault_path",)
            ),
            warnings=(),
        )
    if not os.path.isfile(source_path):
        return PolicyContract(
            policy=None,
            source_path=source_path,
            source_role=source_role,
            policy_version=None,
            policy_digest=None,
            status="policy_invalid",
            errors=("policy_path_not_found:" + source_path,),
            warnings=(),
        )
    try:
        loaded, warnings = load_policy_with_warnings(source_path)
    except (OSError, TypeError, ValueError, KeyError) as exc:
        return PolicyContract(
            policy=None,
            source_path=source_path,
            source_role=source_role,
            policy_version=None,
            policy_digest=None,
            status="policy_invalid",
            errors=(str(exc),),
            warnings=(),
        )

    digest = policy_digest(loaded)
    status = policy_status(
        root,
        loaded,
        require_source_sync=False,
        require_contract_metadata=True,
    )
    errors = tuple(status.get("errors") or ())
    if source_role == "bundled_fallback":
        readiness = "policy_missing"
    elif errors:
        readiness = "projection_drift"
    else:
        readiness = "ready"
    return PolicyContract(
        policy=deepcopy(loaded),
        source_path=source_path,
        source_role=source_role,
        policy_version=loaded.get("policy_version"),
        policy_digest=digest,
        status=readiness,
        errors=errors,
        warnings=tuple(list(warnings) + list(status.get("warnings") or ())),
    )


def policy_digest(policy):
    """Return a stable SHA-256 identity for a loaded policy."""
    encoded = json.dumps(_canonicalize(policy), sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _canonicalize(value):
    """Normalize JSON-compatible policy values without mutating the caller input."""
    if isinstance(value, dict):
        return {key: _canonicalize(value[key]) for key in sorted(value)}
    if isinstance(value, list):
        normalized = [_canonicalize(item) for item in value]
        return sorted(normalized, key=lambda item: json.dumps(item, sort_keys=True, separators=(",", ":")))
    if isinstance(value, bool):
        return bool(value)
    return value


def validate_policy(policy, strict=True):
    """Return deterministic validation errors, rejecting unknown keys by default."""
    errors, _ = validate_policy_report(policy, strict=strict)
    return errors


def validate_policy_report(policy, strict=False):
    """Return (errors, warnings), reserving unknown-key rejection for strict mode."""
    errors = []
    warnings = []
    if not isinstance(policy, dict):
        return ["policy_must_be_an_object"], warnings

    for path in REQUIRED_POLICY_PATHS:
        current = policy
        for key in path:
            if not isinstance(current, dict) or key not in current:
                errors.append("missing_policy_key:" + ".".join(path))
                break
            current = current[key]
    for path, expected in _POLICY_TYPES:
        value = _get_path(policy, path)
        if value is not _MISSING and not _matches_type(value, expected):
            errors.append("invalid_policy_type:" + ".".join(path) + ":expected_" + expected)
    errors.extend(_validate_source_documents(policy))
    errors.extend(_validate_routing_keys(policy))
    errors.extend(_validate_routing_rules(policy))
    capabilities = _get_path(policy, ("capabilities",))
    if isinstance(capabilities, dict):
        for name in sorted(capabilities):
            entries = capabilities[name]
            if isinstance(entries, list):
                seen = set()
                duplicate_ids = set()
                duplicates = []
                for entry in entries:
                    identity = json.dumps(_canonicalize(entry), sort_keys=True, separators=(",", ":"))
                    if identity in seen and identity not in duplicate_ids:
                        duplicates.append((identity, entry))
                        duplicate_ids.add(identity)
                    seen.add(identity)
                for _, entry in duplicates:
                    errors.append("duplicate_capability:capabilities." + str(name) + ":" + str(entry))
    for key in sorted(set(policy) - TOP_LEVEL_KEYS):
        message = "unknown_top_level_key:" + key
        (errors if strict else warnings).append(message)
    return errors, warnings


_MISSING = object()
_POLICY_TYPES = (
    (("policy_version",), "integer"),
    (("source_documents",), "list"),
    *((path, "dict") for path in (("frontmatter",), ("routing",), ("freshness",), ("supersession",), ("exceptions",), ("capabilities",))),
    *((path, "list") for path in (("frontmatter", "required"), ("frontmatter", "okm"), ("frontmatter", "status"), ("frontmatter", "kind"), ("frontmatter", "archive_class"), ("routing", "roots"), ("routing", "rules"), ("freshness", "windows_days"), ("freshness", "dated_kinds"), ("exceptions", "paths"), ("exceptions", "operational_kinds"), ("capabilities", "writing"), ("capabilities", "lifecycle"), ("capabilities", "link"), ("capabilities", "rollback"))),
    *((path, "integer") for path in (("frontmatter", "title_max_chars"), ("frontmatter", "tags_min"), ("frontmatter", "tags_max"))),
    (("routing", "confidence_threshold"), "number"),
    *((path, "string") for path in (("routing", "pending_review"), ("routing", "archive"), ("routing", "unknown_owner"), ("supersession", "new_link_field"), ("supersession", "old_link_field"), ("supersession", "archived_status"))),
    (("freshness", "requires_valid_until"), "boolean"),
)


def _get_path(mapping, path):
    current = mapping
    for key in path:
        if not isinstance(current, dict) or key not in current:
            return _MISSING
        current = current[key]
    return current


def _matches_type(value, expected):
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    return isinstance(value, {"dict": dict, "list": list, "string": str}[expected])


_ROUTING_RULE_KEYS = {"id", "precedence", "selector", "target"}
_ROUTING_RULE_ID_RE = re.compile(r"^[a-z][a-z0-9-]*$")
_ALLOWED_SELECTOR_PLACEHOLDERS = {"owner", "area", "topic", "class"}
_ALLOWED_TARGET_PLACEHOLDERS = _ALLOWED_SELECTOR_PLACEHOLDERS | {"slug"}


def _validate_routing_rules(policy):
    routing = _get_path(policy, ("routing",))
    if not isinstance(routing, dict):
        return []
    rules = routing.get("rules")
    if not isinstance(rules, list):
        return []

    allowed_prefixes = set()
    for root in routing.get("roots", []):
        if isinstance(root, str):
            allowed_prefixes.add(root.split("/", 1)[0])
    exceptions = _get_path(policy, ("exceptions", "paths"))
    if isinstance(exceptions, list):
        for path in exceptions:
            if isinstance(path, str):
                allowed_prefixes.add(path.split("/", 1)[0])

    errors = []
    seen_ids = set()
    seen_precedences = set()
    for index, rule in enumerate(rules):
        rule_path = "routing.rules[" + str(index) + "]"
        if not isinstance(rule, dict):
            errors.append("invalid_policy_type:" + rule_path + ":expected_dict")
            continue
        for key in sorted(set(rule) - _ROUTING_RULE_KEYS):
            errors.append("unknown_routing_rule_key:" + rule_path + "." + key)
        for key in sorted(_ROUTING_RULE_KEYS - set(rule)):
            errors.append("missing_policy_key:" + rule_path + "." + key)

        rule_id = rule.get("id")
        if not isinstance(rule_id, str):
            errors.append("invalid_policy_type:" + rule_path + ".id:expected_string")
        elif not _ROUTING_RULE_ID_RE.fullmatch(rule_id):
            errors.append("invalid_routing_rule_id:" + rule_path + ":" + rule_id)
        elif rule_id in seen_ids:
            errors.append("duplicate_routing_rule_id:routing.rules." + rule_id)
        else:
            seen_ids.add(rule_id)

        precedence = rule.get("precedence")
        if not _matches_type(precedence, "integer"):
            errors.append("invalid_policy_type:" + rule_path + ".precedence:expected_integer")
        elif precedence in seen_precedences:
            errors.append("duplicate_routing_rule_precedence:routing.rules." + str(precedence))
        else:
            seen_precedences.add(precedence)

        selector = rule.get("selector")
        selector_placeholders = None
        if not isinstance(selector, str):
            errors.append("invalid_policy_type:" + rule_path + ".selector:expected_string")
        else:
            selector_error, selector_placeholders = _validate_route_template(
                selector,
                allowed_prefixes,
                _ALLOWED_SELECTOR_PLACEHOLDERS,
                require_trailing_slash=True,
                require_markdown=False,
            )
            if selector_error:
                errors.append("invalid_routing_rule_selector:" + rule_path + ":" + selector)

        target = rule.get("target")
        target_placeholders = None
        if not isinstance(target, str):
            errors.append("invalid_policy_type:" + rule_path + ".target:expected_string")
        else:
            target_error, target_placeholders = _validate_route_template(
                target,
                allowed_prefixes,
                _ALLOWED_TARGET_PLACEHOLDERS,
                require_trailing_slash=False,
                require_markdown=True,
            )
            if target_error:
                errors.append("invalid_routing_rule_target:" + rule_path + ":" + target)

        if selector_placeholders is not None and target_placeholders is not None:
            expected_target_placeholders = set(selector_placeholders)
            if "slug" in target_placeholders:
                expected_target_placeholders.add("slug")
            if target_placeholders != expected_target_placeholders:
                errors.append("routing_rule_placeholder_mismatch:" + rule_path)
    return errors


def _validate_routing_keys(policy):
    routing = _get_path(policy, ("routing",))
    if not isinstance(routing, dict):
        return []
    return ["unknown_routing_key:routing." + key for key in sorted(set(routing) - ROUTING_KEYS)]


def _validate_source_documents(policy):
    documents = _get_path(policy, ("source_documents",))
    if not isinstance(documents, list):
        return []
    errors = []
    for index, source_path in enumerate(documents):
        member_path = "source_documents[" + str(index) + "]"
        if not isinstance(source_path, str):
            errors.append("invalid_source_document_type:" + member_path + ":expected_string")
            continue
        if not _is_valid_source_document_path(source_path):
            errors.append("invalid_source_document_path:" + member_path + ":" + source_path.replace("\\", "/"))
    return errors


def _is_valid_source_document_path(source_path):
    if not source_path or os.path.isabs(source_path) or "\\" in source_path:
        return False
    path_parts = source_path.split("/")
    if any(not part for part in path_parts) or "." in path_parts or ".." in path_parts:
        return False
    return bool(SOURCE_DOCUMENT_PATH_RE.fullmatch(source_path))


def _validate_route_template(template, allowed_prefixes, allowed_placeholders, require_trailing_slash, require_markdown):
    if not template or os.path.isabs(template) or "\\" in template:
        return "invalid", None
    if require_trailing_slash:
        if not template.endswith("/"):
            return "invalid", None
        body = template[:-1]
    else:
        body = template
    if require_markdown:
        if not body.endswith(".md"):
            return "invalid", None
        body = body[:-3]
    elif body.endswith(".md"):
        return "invalid", None
    if not body:
        return "invalid", None

    segments = body.split("/")
    if any(not segment or segment == "." or segment == ".." for segment in segments):
        return "invalid", None
    if segments[0] not in allowed_prefixes:
        return "invalid", None

    placeholders = set()
    for segment in segments:
        ok, names = _parse_route_segment(segment, allowed_placeholders)
        if not ok:
            return "invalid", None
        placeholders.update(names)
    return None, placeholders


def _parse_route_segment(segment, allowed_placeholders):
    names = []
    cursor = 0
    while cursor < len(segment):
        char = segment[cursor]
        if char == "{":
            close = segment.find("}", cursor + 1)
            if close == -1:
                return False, []
            name = segment[cursor + 1 : close]
            if not name or not re.fullmatch(r"[a-z][a-z0-9_]*", name):
                return False, []
            if name not in allowed_placeholders:
                return False, []
            names.append(name)
            cursor = close + 1
            continue
        if char == "}":
            return False, []
        if not re.fullmatch(r"[A-Za-z0-9._-]", char):
            return False, []
        cursor += 1
    return True, names


def check_source_sync(vault_root, policy, require_contract_metadata=False):
    """Return deterministic source-document drift errors for a vault policy."""
    if not isinstance(policy, dict):
        return ["invalid_policy_type:policy:expected_dict"]
    version = policy.get("policy_version")
    documents = policy.get("source_documents")
    if not isinstance(documents, list):
        return ["invalid_policy_type:source_documents:expected_list"]
    validation_errors = _validate_source_documents(policy)
    if validation_errors:
        return validation_errors
    root = os.path.realpath(os.path.abspath(vault_root))
    errors = []
    for source_path in documents:
        path_parts = source_path.split("/")
        if os.path.isabs(source_path) or ".." in path_parts:
            errors.append("source_document_outside_vault:" + source_path)
            continue
        absolute_path = os.path.realpath(os.path.abspath(os.path.join(root, *path_parts)))
        try:
            inside_vault = os.path.commonpath((root, absolute_path)) == root
        except ValueError:
            inside_vault = False
        if not inside_vault:
            errors.append("source_document_outside_vault:" + source_path)
            continue
        if not os.path.isfile(absolute_path):
            errors.append("missing_source_document:" + source_path)
            continue
        try:
            with open(absolute_path, encoding="utf-8") as handle:
                contents = handle.read()
        except OSError:
            errors.append("unreadable_source_document:" + source_path)
            continue
        expected_digest = policy_digest(policy) if require_contract_metadata else None
        if not _has_policy_metadata(
            contents,
            version,
            expected_digest=expected_digest,
            expected_contract_id=POLICY_CONTRACT_ID if require_contract_metadata else None,
            expected_source_role="projection" if require_contract_metadata else None,
        ):
            errors.append("source_policy_version_drift:" + source_path + ":expected_" + str(version))
    return errors


def policy_status(
    vault_root,
    policy,
    require_source_sync=False,
    require_contract_metadata=False,
):
    """Return deterministic policy status for read-only callers or fail closed."""
    errors, warnings = validate_policy_report(policy, strict=False)
    errors.extend(check_source_sync(vault_root, policy, require_contract_metadata=require_contract_metadata))
    status = {
        "ok": not errors,
        "policy_version": policy.get("policy_version") if isinstance(policy, dict) else None,
        "policy_digest": policy_digest(policy),
        "errors": errors,
        "warnings": warnings,
        "read_only": True,
    }
    if require_source_sync and errors:
        raise ValueError("policy_source_sync_failed:" + ",".join(errors))
    return status


def _has_policy_metadata(
    contents,
    version,
    expected_digest=None,
    expected_contract_id=None,
    expected_source_role=None,
):
    """Recognize version-only or fully bound governance metadata blocks."""
    blocks = re.findall(r"<!--\s*governance(?:-metadata)?\s*(.*?)-->", contents, flags=re.IGNORECASE | re.DOTALL)
    expected = str(version)
    for block in blocks:
        if not re.search(r"\bpolicy_version\s*[:=]\s*" + re.escape(expected) + r"\b", block):
            continue
        if expected_contract_id is not None and not re.search(
            r"\bcontract_id\s*[:=]\s*" + re.escape(expected_contract_id) + r"\b",
            block,
        ):
            continue
        if expected_digest is not None and not re.search(
            r"\bpolicy_digest\s*[:=]\s*" + re.escape(expected_digest) + r"\b",
            block,
        ):
            continue
        if expected_source_role is not None and not re.search(
            r"\bsource_role\s*[:=]\s*" + re.escape(expected_source_role) + r"\b",
            block,
        ):
            continue
        return True
    return False


def _has_policy_version_metadata(contents, version):
    """Backward-compatible version-only metadata check for legacy callers."""
    return _has_policy_metadata(contents, version)
