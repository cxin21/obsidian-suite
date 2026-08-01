"""内容保鲜校验（知识层 frontmatter 规则）。"""
import re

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
    file_path = file_path.replace("\\", "/")
    if not _has_okm(content):
        return False, "vault 写入必须走 obsidian-suite:writing skill（自动补 frontmatter）。当前内容缺 okm 字段。"
    fm = parse_frontmatter(content)
    kind = fm.get("kind", "").strip()
    okm = fm.get("okm", "").strip().lower()
    valid_until = fm.get("valid_until", "").strip()
    is_knowledge = any(d in file_path for d in KNOWLEDGE_LAYER_DIRS)
    if is_knowledge and not kind:
        return False, "知识保鲜规范：知识层笔记 frontmatter 必须含 `kind`（knowledge|decision|pointer|plan）。"
    if is_knowledge and okm == "dated" and not valid_until:
        return False, "知识保鲜规范：`okm: dated` 必须带 `valid_until: YYYY-MM-DD`。"
    if is_knowledge and kind not in VALID_KINDS:
        return False, f"知识保鲜规范：`kind` 必须是 {'|'.join(VALID_KINDS)} 之一，当前为 '{kind}'。"
    if kind in OPERATIONAL_KINDS:
        if any(d in file_path for d in KNOWLEDGE_LAYER_DIRS):
            hint = "项目 git / CHANGES.md" if kind in ("change", "log") else "项目 test-report/"
            return False, f"知识保鲜规范：知识层禁止 `kind: {kind}`。{kind} 属操作/事件内容，去{hint}。"
    if kind == "plan" and not any(p in file_path for p in PLAN_ALLOWED_PATHS):
        return False, "知识保鲜规范：`kind: plan` 只允许落到 40-Archive/plans/ 或 .superpowers/。"
    return True, ""
