#!/usr/bin/env python3
"""Record successful Codex apply_patch Vault mutations."""

import json
import os
import sys

HOOKS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HOOKS)
sys.path.insert(0, os.path.join(HOOKS, "lib"))
import codex_patch
import config
import state


INBOX_UNPROCESSED = "/00-Inbox/unprocessed/"


def main():
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except (TypeError, json.JSONDecodeError):
        return 0
    if data.get("session_id"):
        os.environ["CODEX_SESSION_ID"] = str(data["session_id"])
    command = str((data.get("tool_input") or {}).get("command") or "")
    cwd = str(data.get("cwd") or os.getcwd())
    for operation in codex_patch.parse_patch(command):
        target = codex_patch.resolve_path(operation.path, cwd)
        normalized = target.replace("\\", "/")
        if operation.action == "delete" or not target.lower().endswith(".md"):
            continue
        if not config.is_vault_path(target):
            continue
        state.log_write(target)
        if INBOX_UNPROCESSED in normalized:
            sys.stderr.write(
                "[obsidian-suite] 新笔记位于 00-Inbox/unprocessed/，"
                "可运行 obsidian-suite:lifecycle 分类。\n"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
