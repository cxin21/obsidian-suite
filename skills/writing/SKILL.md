---
name: obsidian-suite:writing
description: "记一下/写个笔记 → 自动 frontmatter + 写 vault Inbox（Migrated from obsidian-write, excluded backfill/claude-mem integration per user decision）"
trigger: UserPromptSubmit hook 检测"记一下/写/保存"关键词
---

# obsidian-suite:writing

## 触发域
**UserPromptSubmit hook** 检测用户输入含 "记一下/写/保存" 关键词。

## 职责
1. 接收内容
2. 自动 frontmatter（title/created/okm=dated/tags/summary/confidence=0.5）
3. 写 `D:/ObsidianWorkSpace/workspace/00-Inbox/unprocessed/YYYY-MM-DD-{slug}.md`
4. announce："已写入 Inbox，classify 会自动处理"

## frontmatter
```yaml
---
title: "<抽>"
created: YYYY-MM-DD
okm: dated
valid_until: +90d
tags: [<3 keywords>]
confidence: 0.5
summary: |
  <5 句>
---
```

## 不做
- 不判 PARA（classify 处理）
- 不写正式目录
- 不建子目录/MOC
- **不集成 claude-mem**（backfill 单独保留在 `~/.claude/skills/obsidian-backfill/`，不在 plugin 里）

## 关联
- hub hook `pre-write-guard.py` 守护：vault 写入必须含 `okm:` frontmatter
- 由 `obsidian-suite:lifecycle` 的 classify 子逻辑接力处理 PARA 分类
