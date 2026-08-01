---
name: obsidian-suite:kepano-tools
description: "Hub for 5 kepano tools (defuddle / json-canvas / obsidian-bases / obsidian-cli / obsidian-markdown). Routes by user intent to the underlying kepano tool. Loads via the obsidian plugin (kepano/obsidian-skills)."
---

# obsidian-suite:kepano-tools

**Hub 入口**：当用户操作 Obsidian 特定格式或需要命令行访问，路由到对应的 kepano 工具。

5 个底层工具由 `obsidian@obsidian-skills` plugin 提供（已在 `~/.claude/settings.json` 启用）。本 hub 不重复实现。

## 路由逻辑

| 用户说 / 上下文 | 路由到 kepano 工具 |
|---|---|
| "把网页转成 Markdown" / "读网页" / "提取 HTML 内容" / 提到任何 URL 要读 | `defuddle` |
| "Obsidian canvas" / ".canvas" / "画板" / "思维导图" / "流程图"（JSON Canvas 格式） | `json-canvas` |
| "Obsidian Bases" / ".base" / "数据库视图" / "表格视图" / "filter" / "formula" | `obsidian-bases` |
| "Obsidian CLI" / "obsidian 命令行" / "跑 obsidian 命令" / "CLI 操作" | `obsidian-cli` |
| "Obsidian flavored markdown" / "wikilink" / "callout" / "frontmatter" / "Obsidian 笔记语法" / 提到的 `.md` 但需要 Obsidian 专属语法 | `obsidian-markdown` |

## 5 个工具简要

### 1. defuddle
从网页提取干净 Markdown（去导航/广告/杂物），省 token。**优于 WebFetch** 用于标准网页。注意 `-md` 标志。

### 2. json-canvas
编辑 `.canvas` 文件（JSON Canvas Spec 1.0）。含 nodes、edges、groups、connections。

### 3. obsidian-bases
编辑 `.base` 文件（YAML）。含 views、filters、formulas、summaries。常见问题：未加引号的字符串含特殊 YAML 字符。

### 4. obsidian-cli
用 `obsidian` CLI 跟运行中的 Obsidian 交互（读/建/搜笔记、任务、属性）。Obsidian 必须打开。

### 5. obsidian-markdown
Obsidian Flavored Markdown — wikilinks、embeds、callouts、properties、frontmatter、tags 等 Obsidian 专属语法。

## 默认 fallback

如果用户意图不明，**列出 5 个工具让用户选**。不要瞎猜。

## 不做
- 不直接调工具（让底层 kepano skill 执行）
- 不替代 5 个 kepano 工具（它们是上游权威）
- 不缓存结果（每次用户请求都重新路由）

## 关联
- 底层 5 个 kepano skill 由 `obsidian@obsidian-skills` plugin 提供
- 本 hub 仅为统一入口（避免 5 个分散 skill 名字）
