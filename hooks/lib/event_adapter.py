"""Normalize Write, Edit, and MultiEdit calls into one mutation event model."""

import hashlib
import os
import uuid
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class Mutation:
    target_abs: str
    target_rel: str
    operation: str
    scope: str
    capability: str
    pre_sha256: Optional[str]
    proposed_sha256: Optional[str]
    source_index: int


@dataclass(frozen=True)
class MutationEnvelope:
    event_id: str
    batch_id: str
    tool_name: str
    vault_id: Optional[str]
    mutations: tuple[Mutation, ...]
    mixed_scope: bool


_TOOL_NAMES = {
    "write": "Write",
    "edit": "Edit",
    "multiedit": "MultiEdit",
}


def _context_value(vault_context, name, default=None):
    if isinstance(vault_context, dict):
        return vault_context.get(name, default)
    return getattr(vault_context, name, default)


def _new_id(prefix):
    return prefix + "-" + uuid.uuid4().hex


def _event_id(data, key, prefix):
    value = data.get(key)
    if value is None:
        return _new_id(prefix)
    if not isinstance(value, str) or not value.strip():
        raise ValueError("invalid_" + key)
    return value


def _normalize_tool_name(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("invalid_tool_name")
    try:
        return _TOOL_NAMES[value.strip().casefold()]
    except KeyError as exc:
        raise ValueError("unsupported_tool_name") from exc


def _target_abs(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("missing_target")
    return os.path.abspath(os.path.expanduser(value))


def _path_key(value):
    return os.path.normcase(os.path.abspath(value)).replace("\\", "/").casefold()


def _scope(target, vault_context):
    for method_name in ("classify_path", "scope_of", "is_vault_path"):
        method = getattr(vault_context, method_name, None)
        if not callable(method):
            continue
        result = method(target)
        if isinstance(result, str):
            if result in {"governed", "external"}:
                return result
        elif isinstance(result, bool):
            return "governed" if result else "external"
        else:
            raise ValueError("invalid_vault_context_scope")

    raise ValueError("vault_context_scope_unavailable")


def _relative_target(target, scope, vault_context):
    if scope != "governed":
        return ""
    root = _context_value(vault_context, "root_abs")
    if root is None:
        root = _context_value(vault_context, "root_canonical")
    if not root:
        raise ValueError("vault_root_unavailable")
    relative = os.path.relpath(target, os.path.abspath(os.path.expanduser(root)))
    relative = os.path.normcase(relative).replace("\\", "/")
    if relative == ".." or relative.startswith("../"):
        raise ValueError("path_traversal")
    return relative


def _read_existing(target):
    try:
        with open(target, "rb") as handle:
            raw = handle.read()
        return raw.decode("utf-8"), hashlib.sha256(raw).hexdigest()
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError("target_read_failed") from exc


def _digest(content):
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _capability(data, tool_input, target_input):
    value = (
        target_input.get("capability")
        or tool_input.get("capability")
        or data.get("capability")
        or "writing"
    )
    if not isinstance(value, str) or not value.strip():
        raise ValueError("invalid_capability")
    return value


def _apply_edit(content, edit):
    old = edit.get("old_string")
    new = edit.get("new_string")
    if not isinstance(old, str) or not old or not isinstance(new, str):
        raise ValueError("invalid_edit_shape")
    replace_all = edit.get("replace_all", False)
    if not isinstance(replace_all, bool):
        raise ValueError("invalid_edit_shape")
    if old not in content:
        raise ValueError("edit_preimage_mismatch")
    if replace_all:
        return content.replace(old, new)
    return content.replace(old, new, 1)


def _mutation(
    target,
    scope,
    relative,
    operation,
    capability,
    pre_sha256,
    proposed_sha256,
    source_index,
):
    return Mutation(
        target_abs=target,
        target_rel=relative,
        operation=operation,
        scope=scope,
        capability=capability,
        pre_sha256=pre_sha256,
        proposed_sha256=proposed_sha256,
        source_index=source_index,
    )


def _write_mutation(data, tool_input, vault_context):
    target = _target_abs(tool_input.get("file_path"))
    content = tool_input.get("content")
    if not isinstance(content, str):
        raise ValueError("invalid_write_content")
    scope = _scope(target, vault_context)
    relative = _relative_target(target, scope, vault_context)
    if os.path.lexists(target):
        _, pre_sha256 = _read_existing(target)
        operation = "edit"
    else:
        pre_sha256 = None
        operation = "create"
    return (_mutation(
        target,
        scope,
        relative,
        operation,
        _capability(data, tool_input, tool_input),
        pre_sha256,
        _digest(content),
        0,
    ),)


def _edit_inputs(tool_name, tool_input):
    if tool_name == "Edit":
        return [tool_input]
    edits = tool_input.get("edits")
    if not isinstance(edits, list) or not edits:
        raise ValueError("invalid_edits")
    if not all(isinstance(edit, dict) for edit in edits):
        raise ValueError("invalid_edit_shape")
    return edits


def _edit_mutations(data, tool_name, tool_input, vault_context):
    edits = _edit_inputs(tool_name, tool_input)
    groups = {}
    ordered = []
    for source_index, edit in enumerate(edits):
        target = _target_abs(edit.get("file_path"))
        key = _path_key(target)
        if key not in groups:
            scope = _scope(target, vault_context)
            relative = _relative_target(target, scope, vault_context)
            if scope == "external":
                groups[key] = {
                    "target": target,
                    "scope": scope,
                    "relative": relative,
                    "content": None,
                    "pre_sha256": None,
                    "mutations": [],
                }
            else:
                content, pre_sha256 = _read_existing(target)
                groups[key] = {
                    "target": target,
                    "scope": scope,
                    "relative": relative,
                    "content": content,
                    "pre_sha256": pre_sha256,
                    "mutations": [],
                }
            ordered.append(groups[key])
        group = groups[key]
        if group["scope"] == "external":
            group["mutations"].append((source_index, edit))
            continue
        group["content"] = _apply_edit(group["content"], edit)
        group["mutations"].append((source_index, edit))

    mutations = []
    for group in ordered:
        proposed_sha256 = (
            _digest(group["content"]) if group["scope"] == "governed" else None
        )
        for source_index, edit in group["mutations"]:
            mutations.append(_mutation(
                group["target"],
                group["scope"],
                group["relative"],
                "edit",
                _capability(data, tool_input, edit),
                group["pre_sha256"],
                proposed_sha256,
                source_index,
            ))
    return tuple(sorted(mutations, key=lambda item: item.source_index))


def normalize_tool_event(data: dict, *, vault_context) -> MutationEnvelope:
    """Return a normalized, read-only description of one tool event."""
    if not isinstance(data, dict):
        raise ValueError("invalid_event_data")
    tool_name = _normalize_tool_name(data.get("tool_name"))
    tool_input = data.get("tool_input")
    if not isinstance(tool_input, dict):
        raise ValueError("invalid_tool_input")

    if tool_name == "Write":
        mutations = _write_mutation(data, tool_input, vault_context)
    else:
        mutations = _edit_mutations(data, tool_name, tool_input, vault_context)
    scopes = {item.scope for item in mutations}
    return MutationEnvelope(
        event_id=_event_id(data, "event_id", "event"),
        batch_id=_event_id(data, "batch_id", "batch"),
        tool_name=tool_name,
        vault_id=_context_value(vault_context, "vault_id"),
        mutations=tuple(mutations),
        mixed_scope=len(scopes) > 1,
    )


def envelope_from_metadata(metadata: dict) -> MutationEnvelope:
    """Rehydrate a persisted pre-tool envelope for post-tool observation."""
    if not isinstance(metadata, dict):
        raise ValueError("invalid_envelope_metadata")
    mutations = metadata.get("mutations")
    if not isinstance(mutations, list) or not mutations:
        raise ValueError("missing_envelope_mutations")
    try:
        normalized = tuple(Mutation(**mutation) for mutation in mutations)
    except (TypeError, ValueError) as exc:
        raise ValueError("invalid_envelope_mutation") from exc
    scopes = {mutation.scope for mutation in normalized}
    return MutationEnvelope(
        event_id=metadata.get("event_id"),
        batch_id=metadata.get("batch_id"),
        tool_name=metadata.get("tool_name", ""),
        vault_id=metadata.get("vault_id"),
        mutations=normalized,
        mixed_scope=bool(metadata.get("mixed_scope", len(scopes) > 1)),
    )


__all__ = ["Mutation", "MutationEnvelope", "envelope_from_metadata", "normalize_tool_event"]
