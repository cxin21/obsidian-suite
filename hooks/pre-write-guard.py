#!/usr/bin/env python3
"""obsidian-suite hub hook: skill-marker 门禁 + 内容保鲜（纵深防御）。

PreToolUse:Write|Edit|MultiEdit → vault 路径无有效 skill marker 则 deny。
Write 额外跑 guard.check_freshness（有完整 content）。

v0.2（2026-08-01）：删除 v0.1 硬编码 VAULT_MARKER_PATH/VAULT_MARKER_WORKSPACE，
改由 hooks/lib/config.py 解析 vault（OBSIDIAN_VAULT_PATH env → cwd 向上找 .obsidian/）。
marker 落点走 hooks/lib/state.py（M2：skill 调用由 writing skill 指令层调
hooks/lib/mark.py drop 落 marker，TTL 默认 5 分钟）。内容保鲜规则在 hooks/lib/guard.py。

Trigger: Claude Code PreToolUse:Write|Edit|MultiEdit
Inputs (stdin JSON):
  {tool_name: "Write"|"Edit"|"MultiEdit", tool_input: {...}, ...}

Behavior:
  - 读 stdin JSON；非 JSON / OBSIDIAN_BYPASS_SKILL=1 / 无 vault 目标 → 原样透传（allow）
  - vault 路径无有效 skill marker → deny（提示先调 Skill(obsidian-suite:writing)）
  - tool == Write → 额外跑 guard.check_freshness(content, path)，不过则 deny
  - 对每个 vault 目标 state.log_write，然后透传（allow）
  - 任何异常 → try/except → exit 0 allow（fail-open，内容校验兜底仅 Write）
"""
import json
import os
import sys

_HOOKS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HOOKS, "lib"))
import config
import guard
import state

BYPASS_ENV = "OBSIDIAN_BYPASS_SKILL"


def _targets(tool_name, tool_input):
    if tool_name == "Write":
        return [tool_input.get("file_path", "")]
    if tool_name == "Edit":
        return [tool_input.get("file_path", "")]
    if tool_name == "MultiEdit":
        return [e.get("file_path", "") for e in (tool_input.get("edits") or [])]
    return []


def _deny(reason):
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
        "permissionDecision": "deny", "permissionDecisionReason": reason}})


def main():
    raw = sys.stdin.read()
    try:
        data = json.loads(raw)
    except Exception:
        sys.stdout.write(raw)
        return 0
    if os.environ.get(BYPASS_ENV) == "1":
        sys.stdout.write(raw)
        return 0
    tool_input = data.get("tool_input") or {}
    tool_name = (data.get("tool_name") or "").lower()
    tool_name = {"write": "Write", "edit": "Edit", "multiedit": "MultiEdit"}.get(tool_name, tool_name)
    targets = _targets(tool_name, tool_input)
    vault_targets = [t for t in targets if t and config.is_vault_path(t)]
    if not vault_targets:
        sys.stdout.write(raw)
        return 0
    if not state.has_valid_skill_marker():
        sys.stdout.write(_deny(
            "vault 写入必须先调 Skill(obsidian-suite:writing)（自动落 marker，TTL 默认 5 分钟）。"
            "请取消当前 Write/Edit，调技能后重试。绕过：OBSIDIAN_BYPASS_SKILL=1。"))
        return 0
    if tool_name == "Write":
        content = tool_input.get("content") or ""
        ok, reason = guard.check_freshness(content, vault_targets[0])
        if not ok:
            sys.stdout.write(_deny(reason))
            return 0
    for t in vault_targets:
        state.log_write(t)
    sys.stdout.write(raw)
    return 0


if __name__ == "__main__":
    sys.exit(main())
