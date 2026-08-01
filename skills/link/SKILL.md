---
name: link
description: "新笔记写入后自动找应 backlink 的已有笔记. Migrated from obsidian-link."
trigger: PostToolUse:Write hook 已实现（仅记录）；backlink 建议由 agent 调本 skill
---

# obsidian-suite:link

## 触发域
**PostToolUse:Write hook** 已实现（仅记录）；backlink 建议由 agent 调本 skill 生成。

> **触发前置（v0.2）**：写 vault 文件（含生成的 `.link-suggestions-*` 建议文件）前，先执行 `python "${CLAUDE_PLUGIN_ROOT}/hooks/lib/mark.py" drop` 落 marker，否则被 `pre-write-guard` deny。

## 职责
1. 读新笔记（title + tags + summary）
2. 语义匹配已有笔记
3. 输出建议到 `00-Inbox/processed/.link-suggestions-YYYY-MM-DD.md`
4. **不直接改 vault**——等人批准

## 输出格式
```markdown
# Link Suggestions YYYY-MM-DD

## X.md 建议 backlink 到：
- [[30-Resources/Y]] — 匹配理由
- [[30-Resources/Z]] — 匹配理由
```

## 不做
- 不直接改 vault
- 不超过 5 个建议/笔记
- 不主动通知人

## 关联
- 由 `obsidian-suite:writing` 写新笔记后触发
- 输出供人审核，不由 agent 直接 edit vault
