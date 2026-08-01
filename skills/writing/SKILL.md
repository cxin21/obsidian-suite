---
name: writing
description: "Create and update formal Obsidian vault notes through deterministic rendering and one-time authorization. Use when the user says 记一下、写个、保存, or explicitly invokes obsidian-suite:writing. Do not use for claude-mem backfill."
---

# obsidian-suite:writing

Use this skill for a user-authorized Obsidian note write. The skill is the
routing and instruction layer; the deterministic implementation is
`hooks/lib/writer.py`. Do not construct Markdown by hand and do not call
`Write` directly for a vault note.

## Inputs contract

Pass a JSON request to `from hooks.lib import writer; writer.build(req)` (or to
the equivalent CLI wrapper) with these fields:

| Input | Required | Contract |
| --- | --- | --- |
| `title` | yes | Human-readable note title; also determines the normalized filename slug. |
| `body` | yes | Markdown body. Keep metadata out of the body. |
| `tags` | yes | Tuple/list of tags. |
| `source` | yes | Provenance string for the note. |
| `note_type` | yes | `formal` or `artifact`; ordinary writing uses `formal`. |
| `destination_intent` | yes | One of `inbox_unprocessed`, `inbox_processed`, `pending_review`, `resources`, `areas`, `projects`, `archive`, or `explicit`. |
| `explicit_target` | conditional | Required only when `destination_intent` is `explicit`; use a vault-relative path. |
| `valid_until` | no | ISO date override for formal notes. When omitted, the writer uses `created + 90 days`. |

The writer also accepts update/artifact fields when their operation requires
them (`source_sha256`, `artifact_kind`, and `artifact_target`) and supports
`dry_run=True`. An update must carry the current source hash; the writer never
modifies the existing note.

## Workflow

1. Build a `writer.WriteRequest` from the user's approved content. Preserve
   Unicode text and pass the exact body that will be written.
2. Configure the writer for the active vault and ticket state directory when
   running outside the plugin's configured process.
3. Call the deterministic entry point:

   ```python
   from hooks.lib import writer

   req = writer.WriteRequest(
       title="迁移决定",
       body="保留这段正文。",
       tags=("decision",),
       source="conversation",
       note_type="formal",
       destination_intent="inbox_unprocessed",
   )
   result = writer.build(req)
   ```

   The shell equivalent is `py -3 hooks/lib/writer.py build --json
   <req.json>` when the CLI entry point is available.
4. Inspect `result.ticket`, `result.content`, `result.content_sha256`, and
   `result.canonical_target`. Do not alter `result.content` after authorization;
   its SHA-256 is bound into the one-time ticket.
5. Invoke Claude Code `Write` with `result.content` and
   `result.canonical_target`. Include the ticket envelope expected by the
   PreToolUse guard. The guard validates the target, content hash, note kind,
   and ticket, then consumes the ticket exactly once.
6. Report the canonical target after the guarded write succeeds. The
   PostToolUse lifecycle hook can then hand the note to later classification.

For an update, call `writer.build` with the existing note's
`source_sha256`. Use the returned ticket with the exact `old_string` and
`new_string` in the guarded `Edit`; never replace the source file directly.
Use `dry_run=True` to render and inspect content without writing a file or
creating a redeemable ticket.

## Failure handling

| Code | Meaning | Remediation |
| --- | --- | --- |
| `OSW-301` | A probable vault write has no valid authorization ticket. | Stop; rebuild through this skill and use the returned ticket. Never forge metadata. |
| `OSW-302` | The target attempts path traversal or escapes the vault. | Choose a vault-relative destination and rebuild; do not weaken the guard. |
| `OSW-303` | Vault containment cannot be determined. | Fail closed, fix vault configuration, then retry. |

The writer can also report deterministic conflicts such as `OSW-202` for an
existing create target, `OSW-205` for stale update source content, and
frontmatter validation errors. Keep the existing file on any conflict and ask
for a new authorized operation. Ticket-store failures such as `OSW-103`
(consumed/replay) and `OSW-105` (content or patch hash mismatch) mean the
original authorization cannot be reused; rebuild from the current request.

## Examples

### Chinese note

```python
req = writer.WriteRequest(
    title="会议决定：迁移完成",
    body="完成插件迁移，并保留回滚路径。",
    tags=("决策", "迁移"),
    source="conversation",
    note_type="formal",
    destination_intent="inbox_unprocessed",
)
result = writer.build(req)
# Write(result.content, result.canonical_target, ticket=result.ticket.id)
```

### YAML-special title

Titles containing colons, quotes, brackets, or hash characters are ordinary
input. Pass the title unchanged and let the frontmatter renderer quote it:

```python
req = writer.WriteRequest(
    title='Title: "quoted" [v2] #tag',
    body="The title is serialized as YAML safely.",
    tags=("example",),
    source="conversation",
    note_type="formal",
    destination_intent="inbox_unprocessed",
)
result = writer.build(req)
```

### Dry run

```python
req = writer.WriteRequest(
    title="Preview only",
    body="Inspect this before authorizing a write.",
    tags=("preview",),
    source="conversation",
    note_type="formal",
    destination_intent="inbox_unprocessed",
    dry_run=True,
)
result = writer.build(req)
# Inspect result.content; do not pass its synthetic ticket to Write.
```

## Bypass

The only bypass is `OBSIDIAN_BYPASS_SKILL=1`, and it may be set only after the
user explicitly authorizes bypassing the writing skill and guard. Record the
reason, scope, and affected path in a decision note. Without that explicit
authorization, do not set the variable, do not write a vault file manually,
and do not treat frontmatter that merely looks formal as authorization.
