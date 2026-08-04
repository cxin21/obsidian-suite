---
name: link
description: "新笔记写入后生成 backlink 和 MOC 建议；用户接受后才通过 link manifest 应用。"
trigger: Invoke after a governed capture or when the user asks for link/MOC maintenance.
---

# obsidian-suite:link

Link discovery is advisory by default. Read the new note and a bounded set of relevant existing notes, then return backlink or MOC suggestions with reasons. Do not edit the vault while proposing.

## Workflow

1. Validate the target note against plugin `docs/vault-policy.yaml` (`policy_version: 1`).
2. Read title, tags, summary, owner, and existing wikilinks.
3. Propose no more than five strong links per note. Low-confidence suggestions stay unapplied.
4. Convert accepted suggestions into an exact link manifest; there are no direct maintenance writes.
5. Accept the manifest and drop the link capability:

Run from `${CLAUDE_PLUGIN_ROOT}`:

```powershell
python hooks/lib/mark.py accept --capability link --manifest-file MANIFEST.json
python hooks/lib/mark.py drop --capability link --manifest MANIFEST_ID
```

6. Run `apply_manifest`, then `verify_manifest`. The transaction retains its backup, pre-image SHA-256, and post-image SHA-256. If recovery is needed, the host adapter must first consume the exact accepted rollback capability at the pre-write authorization boundary and only then invoke low-level `rollback_manifest` with the matching backup. `rollback_manifest` does not enforce capability state itself and must not be called directly by an agent or user-facing workflow.

The link capability is one-shot per accepted target operation. It cannot authorize a different target, operation, vault, policy version, or manifest.

## Four-quadrant handling

- 共同已知: apply only the explicitly accepted link scope.
- 我的未知: ask for the missing owner or boundary.
- 你的未知: explain relevant links, conflicts, and maintenance cost.
- 共同未知: propose a small experiment; do not create speculative links.

Quadrant is event and manifest metadata, not note frontmatter.

## Boundaries and recovery

- no direct maintenance writes
- delete is unsupported
- no implicit reorder
- no implicit archive
- no silent backlink, MOC, move, or overwrite
- rollback refuses unexpected drift
- on an uncertain claim, reissue the capability and never delete an uncertain claim file
- `OBSIDIAN_BYPASS_SKILL=1` must log reason, actor, target, and timestamp; `bypass logging fails -> deny`

The human-readable linking/content rules live in the configured Vault at `<vault>/docs/FILE-CONTENT-SPEC.md`; do not fabricate a plugin-local copy.

## Proposal contract

The read-only linker returns at most five deterministic suggestions; link suggestions are capped at 5. Each
suggestion includes `target`, `score`, `reasons`, `reciprocal`, `kind`, and an
`apply_operation` proposal. The proposal is data only; it must not be applied
during discovery. Self-links, duplicate targets, unresolved wikilinks, unsafe
paths, and archived-only targets are excluded unless the source explicitly
requests historical context.

When five or more strong targets are found, the result is a `kind: moc`
advisory candidate with `apply_operation: null` and a sorted `moc_plan.targets`
list. Review that plan before converting any accepted scope into a link
manifest.

Use the following sequence for every maintenance request:

1. Propose: run the read-only linker and record the snapshot digest.
2. Review: inspect every target, reason, reciprocal flag, and operation scope.
3. Accept: retain only the explicitly accepted operations and create a link
   capability-scoped manifest.
4. Apply: use `mark.py accept`, `mark.py drop`, `apply_manifest`, and then
   `verify_manifest` through the governed transaction path.
5. Verify: confirm post-image hashes, the expected backlink state, and an
   unchanged advisory plan for an idempotent rerun.
