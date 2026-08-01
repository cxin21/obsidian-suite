#!/usr/bin/env python3
"""PreToolUse:Skill → obsidian-suite:writing 被调时自动落 skill marker（M1）。"""
import json, os, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import state

WRITING_SKILL = "obsidian-suite:writing"

def main():
    raw = sys.stdin.read()
    try:
        data = json.loads(raw)
    except Exception:
        sys.stdout.write(raw); return 0
    skill = (data.get("tool_input") or {}).get("skill", "")
    if skill == WRITING_SKILL:
        state.drop_skill_marker()
    sys.stdout.write(raw); return 0

if __name__ == "__main__":
    sys.exit(main())
