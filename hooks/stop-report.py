#!/usr/bin/env python3
"""Stop → 输出本会话 vault 写入报告。"""
import os, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import state

def main():
    try:
        writes = state.load_state().get("writes", [])
    except Exception:
        writes = []
    if writes:
        paths = "\n  ".join(w["path"] for w in writes[-10:])
        sys.stderr.write(f"[obsidian-suite] 本会话写入 {len(writes)} 个 vault 笔记：\n  {paths}\n")
    return 0

if __name__ == "__main__":
    sys.exit(main())
