---
name: obsidian-suite:lifecycle
description: STUB (Phase 1) — Note lifecycle management (classify + consolidate + report as a hub). Phase 2 fills in real logic from 3 local skills.
---

# obsidian-suite:lifecycle

**Status**: STUB — Phase 1 placeholder
**Phase 2**: Merge full logic from `~/.claude/skills/obsidian-classify/` + `obsidian-consolidate/` + `obsidian-report/`.

## Phase 2 Routing

| Trigger | Routes To |
|---|---|
| PostToolUse:Write hook fires (after vault write) | classify (PARA + OKM + confidence) |
| Session ends (Stop hook) | consolidate (merge / archive) |
| User says "生成报告 / 仪表盘" | report |

## Phase 1 Behavior

Returns the STUB notice.
