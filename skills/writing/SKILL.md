---
name: writing
description: "记一下/写个笔记 → 自动 frontmatter + 写 vault Inbox（Migrated from obsidian-write, excluded backfill/claude-mem integration per user decision）"
trigger: UserPromptSubmit hook 检测"记一下/写/保存"关键词
---

# obsidian-suite:writing

## 触发域
**UserPromptSubmit hook** 检测用户输入含 "记一下/写/保存" 关键词。

## 触发前置（v0.2）
- 本 skill 被调用时，`pre-skill-marker` hook 会自动落 marker（TTL 默认 5 分钟）。
- 之后对 vault 的 Write/Edit/MultiEdit 才会被 `pre-write-guard` 放行。
- **不调本 skill 直接写 vault → 会被 deny。** 绕过：`OBSIDIAN_BYPASS_SKILL=1`。
- vault 路径：`OBSIDIAN_VAULT_PATH` env（逗号分隔多 vault），未设置则从 cwd 向上找 `.obsidian/`。

## 职责
1. 接收内容
2. 自动 frontmatter（title/created/okm=dated/kind/tags/summary/confidence=0.5）
3. 写 `<vault>/00-Inbox/unprocessed/YYYY-MM-DD-{slug}.md`（vault 根取 `OBSIDIAN_VAULT_PATH` env 或 `.obsidian/` 自动发现，见「触发前置」）
4. announce："已写入 Inbox，classify 会自动处理"

## frontmatter
```yaml
---
title: "<抽>"
created: YYYY-MM-DD
status: draft
okm: dated
kind: knowledge|decision|pointer|plan
valid_until: +90d
tags: [<3-5 keywords>]
confidence: 0.5
summary: |
  <1-5 句结论>
source: <URL 或本地路径>
---
```

`kind` 从 `knowledge|decision|pointer|plan` 中选一（必填，pre-write-guard 会校验）。

## 不做
- 不判 PARA（classify 处理）
- 不建子目录/MOC
- **不集成 claude-mem**（backfill 单独保留在 `~/.claude/skills/obsidian-backfill/`，不在 plugin 里）
- 不写正式目录（classify 处理）；frontmatter 规范见 `<vault>/docs/FILE-CONTENT-SPEC.md`（vault 根同上）
- **知识层禁 change/evidence/log**：变更流水去项目 git/CHANGES.md，测试证据/真测去项目 test-report/，CI 日志去 log.md——这类操作/事件内容不写 vault（pre-write-guard 会 deny）

## 关联
- hub hook `pre-write-guard.py` 守护：vault 写入必须含 `okm:` frontmatter
- 由 `obsidian-suite:lifecycle` 的 classify 子逻辑接力处理 PARA 分类
