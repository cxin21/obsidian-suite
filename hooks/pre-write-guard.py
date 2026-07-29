#!/usr/bin/env python3
"""obsidian-suite hub hook: pre-write-guard

Phase 1 STUB — full logic lands in Phase 2 (migrate from pre-write-obsidian-skill-required.js)

Phase 2 behavior:
  - Read stdin JSON {tool_name, tool_input: {file_path, content}}
  - Only enforce on vault paths: D:\\ObsidianWorkSpace\\workspace/**/*.md
  - Skip /.obsidian/ and /processed/.link-suggestions-*
  - Bypass with OBSIDIAN_BYPASS_SKILL=1
  - Detect frontmatter `okm:` field in first 15 lines
  - If missing okm -> deny + prompt to use Skill(obsidian-suite:writing)
  - Output: {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "..."}}
  - Always exit 0 (error != deny)
"""
import json
import sys


def main() -> int:
    raw = sys.stdin.read()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        sys.stdout.write(raw)
        return 0

    tool_input = data.get("tool_input") or {}
    file_path = tool_input.get("file_path") or tool_input.get("path") or ""
    content = tool_input.get("content") or ""

    # Phase 2 placeholder: pass everything through.
    # Full logic (frontmatter check, path validation, deny output) lands in Task 2.
    sys.stdout.write(raw)
    return 0


if __name__ == "__main__":
    sys.exit(main())
