#!/usr/bin/env python3
"""Adapt Codex apply_patch events to the governed Claude write guard."""

import importlib.util
import io
import json
import os
import sys


HOOKS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HOOKS)
sys.path.insert(0, os.path.join(HOOKS, "lib"))
import codex_patch
import config


def _deny(reason):
    return json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        },
        ensure_ascii=False,
    )


def _load_governed_guard():
    path = os.path.join(HOOKS, "pre-write-guard.py")
    spec = importlib.util.spec_from_file_location("obsidian_suite_governed_guard", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run_governed_guard(module, event):
    old_stdin, old_stdout = sys.stdin, sys.stdout
    try:
        sys.stdin = io.StringIO(json.dumps(event, ensure_ascii=False))
        sys.stdout = io.StringIO()
        module.main()
        return sys.stdout.getvalue()
    finally:
        sys.stdin, sys.stdout = old_stdin, old_stdout


def _event_for_operation(data, operation, target, cwd):
    original_input = data.get("tool_input") or {}
    capability = original_input.get("capability") or data.get("capability") or "writing"
    if operation.action == "add":
        return {
            **data,
            "tool_name": "Write",
            "cwd": cwd,
            "tool_input": {
                "file_path": target,
                "content": operation.added_text,
                "capability": capability,
            },
        }
    if operation.action == "update" and operation.old_text:
        return {
            **data,
            "tool_name": "Edit",
            "cwd": cwd,
            "tool_input": {
                "file_path": target,
                "old_string": operation.old_text,
                "new_string": operation.added_text,
                "capability": capability,
            },
        }
    return None


def main():
    raw = sys.stdin.read()
    try:
        data = json.loads(raw or "{}")
    except (TypeError, json.JSONDecodeError):
        return 0
    command = str((data.get("tool_input") or {}).get("command") or "")
    cwd = str(data.get("cwd") or os.getcwd())
    guard = _load_governed_guard()
    for operation in codex_patch.parse_patch(command):
        target = codex_patch.resolve_path(operation.path, cwd)
        if not target.lower().endswith(".md") or not config.is_vault_path(target):
            continue
        if operation.action == "delete":
            sys.stdout.write(_deny("delete is unsupported for governed Vault notes"))
            return 0
        event = _event_for_operation(data, operation, target, cwd)
        if event is None:
            sys.stdout.write(_deny("patch_context_unavailable: update hunk is incomplete"))
            return 0
        result = _run_governed_guard(guard, event)
        if result:
            sys.stdout.write(result)
            return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
