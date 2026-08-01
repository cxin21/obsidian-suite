#!/usr/bin/env python3
"""obsidian-suite hub hook: pre-write-guard

Enforces vault writes go through obsidian-suite:writing (okm frontmatter required).
Migrated from ~/.claude/hooks/pre-write-obsidian-skill-required.js (Phase 2 of obsidian-suite).

Trigger: Claude Code PreToolUse:Write event
Inputs (stdin JSON):
  {tool_name: "Write", tool_input: {file_path: "...", content: "..."}, ...}

Behavior:
  - Read stdin JSON
  - Only enforce on vault paths: D:\\ObsidianWorkSpace\\workspace/**/*.md
  - Skip /.obsidian/ and /processed/.link-suggestions-*
  - Bypass with OBSIDIAN_BYPASS_SKILL=1
  - Detect frontmatter `okm:` field in first 15 lines
  - If missing okm -> deny + prompt to use Skill(obsidian-suite:writing)
  - Output: {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "..."}}
  - Always exit 0 (error != deny)
"""

import json
import os
import sys

VAULT_MARKER_PATH = "ObsidianWorkSpace"
VAULT_MARKER_WORKSPACE = "/workspace/"
SKIP_OBSIDIAN_DIR = "/.obsidian/"
SKIP_LINK_SUGGESTIONS = "/processed/.link-suggestions-"
FRONTMATTER_LINES = 15
BYPASS_ENV = "OBSIDIAN_BYPASS_SKILL"


def is_vault_path(path: str) -> bool:
    """Return True if path looks like a vault markdown file."""
    if not path:
        return False
    if VAULT_MARKER_PATH not in path:
        return False
    if VAULT_MARKER_WORKSPACE not in path:
        return False
    if not path.endswith(".md"):
        return False
    return True


def has_okm_frontmatter(content: str) -> bool:
    """Return True if first 15 lines contain an `okm:` field."""
    if not content:
        return False
    head = "\n".join(content.split("\n")[:FRONTMATTER_LINES])
    return bool(__import__("re").search(r"^okm:", head, flags=__import__("re").MULTILINE))


def deny_payload(reason: str) -> dict:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def main() -> int:
    raw = sys.stdin.read()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        sys.stdout.write(raw)
        return 0

    # 0. Bypass switch
    if os.environ.get(BYPASS_ENV) == "1":
        sys.stdout.write(raw)
        return 0

    tool_input = data.get("tool_input") or {}
    file_path = tool_input.get("file_path") or tool_input.get("path") or ""
    content = tool_input.get("content") or ""

    # 1. Only enforce on vault paths
    if not is_vault_path(file_path):
        sys.stdout.write(raw)
        return 0

    # 2. Skip .obsidian internal dir
    if SKIP_OBSIDIAN_DIR in file_path:
        sys.stdout.write(raw)
        return 0

    # 3. Skip obsidian-suite:link output files
    if SKIP_LINK_SUGGESTIONS in file_path:
        sys.stdout.write(raw)
        return 0

    # 4. Check frontmatter for okm: field
    if has_okm_frontmatter(content):
        sys.stdout.write(raw)
        return 0

    # 5. Missing okm -> deny + prompt to use Skill
    reason = (
        "vault 写入必须走 obsidian-suite:writing skill（自动补 frontmatter + 触发 "
        "obsidian-suite:link / obsidian-suite:lifecycle 链路）。当前内容缺 okm 字段 — "
        "这是 obsidian-suite:writing 的标准指纹。请取消当前 Write 工具调用，"
        "调 Skill(obsidian-suite:writing) 重新落盘。如确需绕过（Bash 脚本 / 临时调试 / "
        "用户显式覆盖），先告知用户让其说『绕过 hook』，或环境变量 OBSIDIAN_BYPASS_SKILL=1。"
    )
    sys.stdout.write(json.dumps(deny_payload(reason)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
