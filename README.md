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
