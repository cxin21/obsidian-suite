#!/usr/bin/env python3
"""Emit a Codex-compatible, read-only session write report."""

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import state


def main():
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except (TypeError, json.JSONDecodeError):
        data = {}
    if data.get("session_id"):
        os.environ["CODEX_SESSION_ID"] = str(data["session_id"])
    try:
        writes = state.load_state().get("writes", [])
    except Exception:
        writes = []
    paths = list(dict.fromkeys(item.get("path", "") for item in writes if isinstance(item, dict)))
    if paths:
        sys.stderr.write(
            "[obsidian-suite] 本会话写入 " + str(len(paths)) + " 个 Vault 笔记：\n  "
            + "\n  ".join(paths[-10:])
            + "\n"
        )
    sys.stdout.write("{}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
