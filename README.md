# obsidian-suite

Unified Obsidian vault management for Claude Code — 4 sub-skills + 1 hub hook in one plugin.

Replaces 5 scattered local skills (`obsidian-write`, `obsidian-classify`, `obsidian-consolidate`, `obsidian-link`, `obsidian-report`) and the stand-alone `pre-write-obsidian-skill-required.js` hook.

`obsidian-backfill` stays as a separate skill (does not integrate with claude-mem in this plugin).

## Sub-skills

| Skill | Purpose |
|---|---|
| `obsidian-suite:writing` | Write vault notes with auto frontmatter (`okm:` field) |
| `obsidian-suite:lifecycle` | Note lifecycle: classify (PARA) + consolidate + report |
| `obsidian-suite:link` | Backlink finding + wikilink suggestions |
| `obsidian-suite:kepano-tools` | Hub for 5 kepano tools (defuddle / json-canvas / obsidian-bases / obsidian-cli / obsidian-markdown) |

## Hub Hook

`hooks/hooks.json` registers `pre-write-guard.py` for `PreToolUse:Write`. Enforces vault writes go through `obsidian-suite:writing` (the `okm:` field is the fingerprint).

Bypass: `OBSIDIAN_BYPASS_SKILL=1` env var (only when user explicitly says "绕过 hook").

## 配置（v0.2）

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `OBSIDIAN_VAULT_PATH` | 自动发现 | vault 根路径，逗号分隔多 vault；不设则从 cwd 向上找 `.obsidian/` |
| `OBSIDIAN_SKILL_MARKER_TTL` | `300` | skill marker 有效秒数 |
| `OBSIDIAN_SUITE_STATE_DIR` | `~/.config/obsidian-suite` | 状态目录（marker + 写日志） |
| `OBSIDIAN_BYPASS_SKILL` | 未设 | `1` = 跳过技能门禁（仅用户显式"绕过 hook"时） |

**Marker 机制（M1）**：`obsidian-suite:writing` skill 被调用时，`pre-skill-marker` hook 自动落 marker；`pre-write-guard` 据此放行，有效期由 `OBSIDIAN_SKILL_MARKER_TTL` 控制（默认 300 秒）。未调 skill 直接写 vault 会被 deny。`hooks/lib/mark.py` 保留作手动兜底。

示例（settings.json）：
```json
{ "env": { "OBSIDIAN_VAULT_PATH": "D:\\ObsidianWorkSpace\\workspace" } }
```

## Hooks（v0.2）

| Hook | 事件 | 作用 |
|---|---|---|
| `pre-skill-marker` | PreToolUse:Skill | writing skill 被调时自动落 marker |
| `pre-write-guard` | PreToolUse:Write\|Edit\|MultiEdit | skill-marker 门禁 + 内容保鲜校验 |
| `prompt-intent` | UserPromptSubmit | "记一下/写个/保存"关键词注入引导 |
| `post-write-processor` | PostToolUse:Write | 记录写入 + Inbox 分类提示 |
| `stop-report` | Stop | 会话写入报告 |

## Installation

GitHub source (after this repo is pushed):

```json
{
  "extraKnownMarketplaces": {
    "obsidian-suite-marketplace": {
      "source": {
        "source": "github",
        "repo": "cxin21/obsidian-suite"
      }
    }
  },
  "enabledPlugins": {
    "obsidian-suite@obsidian-suite-marketplace": true
  }
}
```

For local dev, copy this directory to `~/.claude/plugins/obsidian-suite/` and configure settings.json to use a local source.
