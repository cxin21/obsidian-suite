#!/usr/bin/env python3
"""M2 skill-marker CLI: 供 writing skill 指令层调用。
用法: python "${CLAUDE_PLUGIN_ROOT}/hooks/lib/mark.py" drop|status
"""
import os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import state

def main():
    args = sys.argv[1:]
    if not args or args[0] == "drop":
        ok = state.drop_skill_marker()
        print("[obsidian-suite] skill marker dropped" if ok else "[obsidian-suite] marker drop FAILED")
        return 0 if ok else 1
    if args[0] == "status":
        valid = state.has_valid_skill_marker()
        print("[obsidian-suite] marker valid: " + ("yes" if valid else "no"))
        return 0
    print("usage: mark.py drop|status", file=sys.stderr)
    return 2

if __name__ == "__main__":
    sys.exit(main())
