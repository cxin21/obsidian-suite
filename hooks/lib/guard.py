"""内容保鲜校验（知识层 frontmatter 规则）。"""
import re
import validator
from policy import load_policy

VALID_KINDS = ("knowledge", "decision", "pointer", "plan")
OPERATIONAL_KINDS = ("change", "evidence", "log")
KNOWLEDGE_LAYER_DIRS = ("10-Projects/", "20-Areas/", "30-Resources/")
PLAN_ALLOWED_PATHS = ("40-Archive/plans/", ".superpowers/")
FRONTMATTER_LINES = 15

def parse_frontmatter(content):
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
        if not stripped or stripped.startswith("#") or ":" not in stripped:
            continue
        key, _, val = stripped.partition(":")
        val = val.strip()
        if val.startswith(("[", "|", ">", "-")):
            continue
        result[key.strip().lower()] = val.strip("\"'")
    return result

def _has_okm(content):
    if not content:
        return False
    head = "\n".join(content.split("\n")[:FRONTMATTER_LINES])
    return bool(re.search(r"^okm:", head, flags=re.MULTILINE))

def check_freshness(content, file_path):
    """Compatibility adapter preserving the historical ``(ok, reason)`` API."""
    errors = validator.freshness_result(file_path, content, load_policy(""))
    if not errors:
        return True, ""
    messages = {
        "missing_required:okm": "vault 写入必须走 obsidian-suite:writing skill（自动补 frontmatter）。当前内容缺 okm 字段。",
        "missing_required:kind": "知识保鲜规范：知识层笔记 frontmatter 必须含 `kind`（knowledge|decision|pointer|plan）。",
        "missing_valid_until": "知识保鲜规范：`okm: dated` 必须带 `valid_until: YYYY-MM-DD`。",
        "invalid_kind": "知识保鲜规范：`kind` 必须是 knowledge|decision|pointer|plan 之一。",
        "operational_kind_outside_exception": "知识保鲜规范：知识层禁止操作/事件 kind。",
        "plan_outside_allowed_path": "知识保鲜规范：`kind: plan` 只允许落到 40-Archive/plans/ 或 .superpowers/。",
    }
    return False, messages.get(errors[0], errors[0])
