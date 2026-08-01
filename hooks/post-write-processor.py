#!/usr/bin/env python3
"""PostToolUse:Write → 记录写入 + 落 00-Inbox/unprocessed 时提示调 lifecycle。"""
import json, os, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import config, state

INBOX_UNPROCESSED = "/00-Inbox/unprocessed/"

def main():
    raw = sys.stdin.read()
    try:
        data = json.loads(raw)
    except Exception:
        sys.stdout.write(raw); return 0
    tool_input = data.get("tool_input") or {}
    file_path = tool_input.get("file_path") or ""
    if not file_path or not config.is_vault_path(file_path):
        sys.stdout.write(raw); return 0
    state.log_write(file_path)
    normalized = file_path.replace("\\", "/")
    if INBOX_UNPROCESSED in normalized:
        sys.stderr.write("[obsidian-suite] 新笔记落在 00-Inbox/unprocessed/：可调 Skill(obsidian-suite:lifecycle) 做 PARA 分类。\n")
    sys.stdout.write(raw); return 0

if __name__ == "__main__":
    sys.exit(main())
