#!/usr/bin/env python3
"""obsidian-suite hub hook: pre-write-guard

Enforces vault writes go through obsidian-suite:writing (okm frontmatter required)
and carry the knowledge-freshness metadata (kind MUST; dated => valid_until;
no operational kinds in the knowledge layer; plan only in 40-Archive/plans or .superpowers).

Migrated from ~/.claude/hooks/pre-write-obsidian-skill-required.js (Phase 2 of obsidian-suite).
Extended 2026-08-01 with the knowledge-freshness rules (design docs/KNOWLEDGE-FRESHNESS-2026-08-01-design.md §3.2).

Trigger: Claude Code PreToolUse:Write event
Inputs (stdin JSON):
  {tool_name: "Write", tool_input: {file_path: "...", content: "..."}, ...}

Behavior:
  - Read stdin JSON
  - Only enforce on vault paths: D:\\ObsidianWorkSpace\\workspace/**/*.md
  - Skip /.obsidian/ and internal generated files (link-suggestions / consolidate-plan / weekly-report / backfill)
  - Bypass with OBSIDIAN_BYPASS_SKILL=1
  - Existing: frontmatter `okm:` field required in first 15 lines
  - NEW (knowledge-freshness):
      * `kind` is MUST — deny when missing
      * `okm: dated` without `valid_until` -> deny
      * knowledge-layer path (10-Projects/ 20-Areas/ 30-Resources/) with `kind: change|evidence|log` -> deny
      * `kind: plan` outside 40-Archive/plans/ or .superpowers/ -> deny
  - Output: {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "..."}}
  - Always exit 0 (error != deny)
"""
import json
import os
import re
import sys


VAULT_MARKER_PATH = "ObsidianWorkSpace"
VAULT_MARKER_WORKSPACE = "/workspace/"
SKIP_OBSIDIAN_DIR = "/.obsidian/"
SKIP_LINK_SUGGESTIONS = "/processed/.link-suggestions-"
SKIP_CONSOLIDATE = "/pending_review/.consolidate-plan-"
SKIP_WEEKLY = "/processed/.weekly-report-"
SKIP_BACKFILL = "/processed/.backfill-"
FRONTMATTER_LINES = 15
BYPASS_ENV = "OBSIDIAN_BYPASS_SKILL"

# knowledge-freshness 2026-08-01
KNOWLEDGE_LAYER_DIRS = ("10-Projects/", "20-Areas/", "30-Resources/")
OPERATIONAL_KINDS = ("change", "evidence", "log")
VALID_KINDS = ("knowledge", "decision", "pointer", "plan")
PLAN_ALLOWED_PATHS = ("40-Archive/plans/", ".superpowers/")
KIND_FIELD = "kind"
OKM_FIELD = "okm"
VALID_UNTIL_FIELD = "valid_until"


def is_vault_path(path: str) -> bool:
    """Return True if path looks like a vault markdown file."""
    if not path:
        return False
    path = path.replace("\\", "/")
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
    return bool(re.search(r"^okm:", head, flags=re.MULTILINE))


def parse_frontmatter(content: str) -> dict:
    """Minimal YAML-frontmatter parser (no PyYAML dependency).

    Returns a dict of scalar `key: value` pairs from the top `---` block.
    Only simple scalar values are captured (values that start with `[`, `|`,
    `>` or `-` are skipped) so downstream checks only trust plain strings.
    """
    result = {}
    if not content:
        return result
    lines = content.split("\n")
    if not lines or lines[0].strip() != "---":
        return result
    for line in lines[1:]:
        if line.strip() == "---":
            break
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if ":" not in stripped:
            continue
        key, _, val = stripped.partition(":")
        key = key.strip().lower()
        val = val.strip()
        if val.startswith(("[", "|", ">", "-")):
            continue
        result[key] = val.strip("\"'")
    return result


def deny_payload(reason: str) -> dict:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def deny_reason_missing_okm() -> str:
    return (
        "vault 写入必须走 obsidian-suite:writing skill（自动补 frontmatter + 触发 "
        "obsidian-suite:link / obsidian-suite:lifecycle 链路）。当前内容缺 okm 字段 — "
        "这是 obsidian-suite:writing 的标准指纹。请取消当前 Write 工具调用，"
        "调 Skill(obsidian-suite:writing) 重新落盘。如确需绕过（Bash 脚本 / 临时调试 / "
        "用户显式覆盖），先告知用户让其说『绕过 hook』，或环境变量 OBSIDIAN_BYPASS_SKILL=1。"
    )


def check_vault_write(file_path: str, content: str) -> tuple:
    """Enforce all pre-write rules on one vault write.

    Returns (allowed: bool, reason: str). When allowed, reason is "".
    """
    file_path = file_path.replace("\\", "/")
    fm = parse_frontmatter(content)

    # Existing: okm field is the obsidian-suite:writing fingerprint
    if not has_okm_frontmatter(content):
        return False, deny_reason_missing_okm()

    kind = fm.get(KIND_FIELD, "").strip()
    okm = fm.get(OKM_FIELD, "").strip().lower()
    valid_until = fm.get(VALID_UNTIL_FIELD, "").strip()

    # Knowledge-layer scope: only 10-Projects/ 20-Areas/ 30-Resources/ are
    # governed by the freshness rules (kind MUST + dated=>valid_until). Root
    # files (index/log/README), docs/, 99-Templates/, 00-Inbox/, 90-MOCs/,
    # 40-Archive/ and .superpowers/ keep the okm requirement only.
    is_knowledge = any(d in file_path for d in KNOWLEDGE_LAYER_DIRS)

    # NEW 1: kind is MUST (knowledge layer)
    if is_knowledge and not kind:
        return False, (
            "vault 知识保鲜规范（2026-08-01）：知识层笔记 frontmatter 必须含 `kind` 字段 "
            "（knowledge|decision|pointer|plan）。无 kind → 无法判定内容分类。"
            "请取消当前 Write，补齐 kind 后重试。"
        )

    # NEW 2: okm: dated => valid_until required (knowledge layer)
    if is_knowledge and okm == "dated" and not valid_until:
        return False, (
            "vault 知识保鲜规范（2026-08-01）：`okm: dated` 必须带 `valid_until: YYYY-MM-DD`。"
            "缺 valid_until 的 dated 笔记无法进入过期巡检，请补齐后重试。"
        )

    # NEW 2.5: kind must be one of the controlled vocabulary (catches placeholder
    # values like "knowledge|decision|pointer|plan" copied verbatim from templates)
    if is_knowledge and kind not in VALID_KINDS:
        return False, (
            f"vault 知识保鲜规范（2026-08-01）：知识层 `kind` 必须是 "
            f"knowledge|decision|pointer|plan 之一，当前为 '{kind}'。"
            f"请从受控词表选一后重试。"
        )

    # NEW 3: operational kinds forbidden in the knowledge layer
    if kind in OPERATIONAL_KINDS:
        if any(d in file_path for d in KNOWLEDGE_LAYER_DIRS):
            hint = "项目 git / CHANGES.md" if kind in ("change", "log") else "项目 test-report/"
            return False, (
                f"vault 知识保鲜规范（2026-08-01）：知识层路径（10-Projects/ 20-Areas/ "
                f"30-Resources/）下禁止 `kind: {kind}`。{kind} 属操作/事件内容，"
                f"去{hint}，不写 vault。"
            )

    # NEW 4: kind: plan only allowed in 40-Archive/plans/ or .superpowers/
    if kind == "plan":
        if not any(p in file_path for p in PLAN_ALLOWED_PATHS):
            return False, (
                "vault 知识保鲜规范（2026-08-01）：`kind: plan` 只允许落到 "
                "40-Archive/plans/ 或 .superpowers/。当前路径不在允许范围，请移入后重试。"
            )

    return True, ""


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
    file_path = file_path.replace("\\", "/")
    content = tool_input.get("content") or ""

    # 1. Only enforce on vault paths
    if not is_vault_path(file_path):
        sys.stdout.write(raw)
        return 0

    # 2. Skip .obsidian internal dir
    if SKIP_OBSIDIAN_DIR in file_path:
        sys.stdout.write(raw)
        return 0

    # 3. Skip obsidian-suite:link / consolidate-plan / weekly-report / backfill output files
    if any(s in file_path for s in (
        SKIP_LINK_SUGGESTIONS,
        SKIP_CONSOLIDATE,
        SKIP_WEEKLY,
        SKIP_BACKFILL,
    )):
        sys.stdout.write(raw)
        return 0

    # 4. Enforce okm + knowledge-freshness rules
    allowed, reason = check_vault_write(file_path, content)
    if allowed:
        sys.stdout.write(raw)
        return 0

    # 5. Deny
    sys.stdout.write(json.dumps(deny_payload(reason)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
