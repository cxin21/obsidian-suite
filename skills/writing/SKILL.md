---
name: writing
description: "记一下/写个笔记 -> 生成完整 frontmatter，并创建一个受治理的 vault capture。默认写入 Inbox；用户显式指定正式 PARA 目标时直接创建到该目标。"
trigger: UserPromptSubmit detects capture intent such as 记一下, 写个笔记, or 保存.
---

# obsidian-suite:writing

Use this skill for a new note capture. By default it creates one note under `<vault>/00-Inbox/unprocessed/`. When the user explicitly names a target under a formal PARA directory, it creates the note directly at that target after the same validation; it never picks a formal destination on its own.

Fast path: `capture -> classify -> validate -> canonical candidate or pending review`.

The user supplies content and intent. The system derives links, freshness, MOC candidates, and review reasons. During Capture, interrupt only for owner ambiguity, route conflict, formal schema failure, supersede, archive, or overwrite risk. Do not interrupt for tags, backlinks, or MOC membership questions.

## Authorization

Writing uses a capability-scoped one-shot authorization:

Run from `${CLAUDE_PLUGIN_ROOT}`:

```powershell
python hooks/lib/mark.py drop --capability writing
python hooks/lib/mark.py drop --capability writing --target <absolute-target>
```

The capability permits exactly one `create` and is consumed on success. Without `--target` it allows that one create under `00-Inbox` only. With `--target <absolute-target>` it binds the one create to exactly that target, including a formal PARA directory the user explicitly named. It does not permit Edit, MultiEdit, or cross-vault access. There is no global TTL authorization.

A historical timestamp-shaped record remains as legacy Inbox-only compatibility for one Inbox create. Do not rely on that compatibility for new workflows.

## Capture workflow

1. Resolve the configured vault from `OBSIDIAN_VAULT_PATH` or upward `.obsidian/` discovery.
2. Search for an existing canonical note before creating a duplicate.
3. Prepare complete frontmatter and content.
4. Resolve the final target: if the user explicitly supplied a target under a formal PARA root (`10-Projects/`, `20-Areas/`, `30-Resources/`), use that exact target; otherwise default to `<vault>/00-Inbox/unprocessed/YYYY-MM-DD-{slug}.md`. Target precedence: explicit user target > Inbox default > advisory route.
5. Drop the writing capability with that exact target immediately before the Write, then create the note there.
6. Report the created path; for notes that land in the Inbox, lifecycle routing remains a separate reviewed action.

Minimum frontmatter:

```yaml
---
title: "Short title"
created: YYYY-MM-DD
status: draft
okm: dated
kind: knowledge
valid_until: YYYY-MM-DD
tags: [keyword-one, keyword-two, keyword-three]
confidence: 0.5
summary: "One to five sentences."
source: "URL or local source"
---
```

Policy enum: `okm: timeless | dated | pointer`.

Cross-field rules:

- `okm=dated -> valid_until`
- `okm=pointer -> body wikilink`
- `status=archived -> 40-Archive/`
- `kind=plan -> 40-Archive/plans/ or .superpowers/`

Hard constraints block; routing and enrichment remain advisory by default. The full human-readable content contract is in the configured Vault at `<vault>/docs/FILE-CONTENT-SPEC.md`. The plugin executes its `docs/vault-policy.yaml` projection at `policy_version: 1`.

## Boundaries

- Do not write to formal directories unless the user explicitly supplied that exact target; never choose a formal target yourself.
- Do not create MOCs or backlinks implicitly.
- Do not store change/evidence/log operational material in the knowledge layer.
- Do not integrate capture with claude-mem; `obsidian-backfill` remains separate.
- `OBSIDIAN_BYPASS_SKILL=1` requires explicit user approval and an audit event. `bypass logging fails -> deny`.

## Second-brain handoff

After capture, recall starts with INDEX/MOC and returns bounded canonical,
related, freshness, conflict, and gap evidence. Link and MOC suggestions are
advisory and capped at 5; they are reviewed and accepted through a
capability-scoped manifest before any maintenance operation is applied. No
automatic merge, archive, deletion, or reorder follows a capture.
