#!/usr/bin/env python3
"""UserPromptSubmit → 命中写作意图关键词时注入引导（提示非门禁）。"""
import json, sys

KEYWORDS = ("记一下", "写个", "写一篇", "保存", "沉淀", "笔记")
CONTEXT = ("用户想写 Obsidian 笔记。请优先调 Skill(obsidian-suite:writing)（会自动落 marker，"
           "之后的 vault 写入才会被放行）。")

def main():
    raw = sys.stdin.read()
    try:
        data = json.loads(raw)
    except Exception:
        sys.stdout.write(raw); return 0
    prompt = data.get("prompt") or ""
    if any(k in prompt for k in KEYWORDS):
        sys.stdout.write(json.dumps({"hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit", "additionalContext": CONTEXT}}))
        return 0
    sys.stdout.write(raw); return 0

if __name__ == "__main__":
    sys.exit(main())
