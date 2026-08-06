---
name: lifecycle
description: "笔记生命周期 hub：提出 PARA 路由、合并、取代、归档和报告；变更仅通过已接受 manifest 执行。"
domain: PostToolUse records observations; the agent invokes this skill for reviewed lifecycle work.
---

# obsidian-suite:lifecycle

Lifecycle is advisory by default. It reads notes and policy, returns a route or maintenance proposal, and makes no formal-directory change until the user accepts a content-addressed manifest.

Fast path: `capture -> classify -> validate -> canonical candidate or pending review`.

The user supplies content and intent during Capture. The system derives links, freshness, MOC candidates, and review reasons. Only owner ambiguity, route conflict, formal schema failure, supersede, archive, or overwrite risk should interrupt the user; review suggestions stay advisory and never write the Vault directly.

The human routing source is the configured Vault document `<vault>/docs/FILE-ROUTING-GUIDE.md`; content rules come from `<vault>/docs/FILE-CONTENT-SPEC.md`. The executable projection is plugin `docs/vault-policy.yaml`, anchored at `policy_version: 1`.

## Classify and maintain

1. Read the Inbox note and validate its schema.
2. Route by owner, intent, lifecycle, and confidence. Confidence below the policy threshold stays in `00-Inbox/pending_review`; never guess a path.
3. Return a dry-run proposal with exact create/edit/move/restore operations. Four-quadrant context is event and manifest metadata, not note frontmatter.
4. Build and review the manifest. There are no direct maintenance writes.
5. Accept the exact manifest, drop its lifecycle capability, apply, and verify:

Run from `${CLAUDE_PLUGIN_ROOT}`:

```powershell
python hooks/lib/mark.py accept --capability lifecycle --manifest-file MANIFEST.json
python hooks/lib/mark.py drop --capability lifecycle --manifest MANIFEST_ID
python hooks/lib/mark.py apply --manifest-file MANIFEST.json [--backup-root <dir>] [--output <file>]
python hooks/lib/mark.py verify --manifest-file MANIFEST.applied.json
```

Acceptance binds the lifecycle capability to the current policy digest, exact target set, and each target`s operation type. `apply` validates the dropped capability token, calls `transaction.apply_manifest`, records a `completed` event in the transaction journal, and consumes the capability so no zombie token remains. `verify` runs a non-mutating post-image check and exits non-zero on drift. `create`, `edit`, `move`, and `restore` cannot authorize one another.

## Reversible transaction

Use `build_manifest`, `apply_manifest`, and `verify_manifest` in that order. Before mutation, `apply_manifest` creates the manifest's own backup and records the pre-image SHA-256; after mutation it records the post-image SHA-256. Always run verification.

If apply or verification fails, stop and preserve the backup. `rollback_manifest` restores only that manifest's backup, and rollback refuses unexpected drift. Reissue the capability if a claim is uncertain; never delete an uncertain claim file.

Rollback authorization is explicit at the host adapter/pre-write boundary:

Run from `${CLAUDE_PLUGIN_ROOT}`:

```powershell
python hooks/lib/mark.py accept --capability rollback --manifest-file MANIFEST.json
python hooks/lib/mark.py drop --capability rollback --manifest MANIFEST_ID
python hooks/lib/mark.py rollback --backup-root <backup-dir> [--manifest ROLLBACK_MANIFEST_ID]
```

`rollback_manifest` is a low-level transaction API: it validates backup provenance and drift, but it does not inspect or consume state capability. The host adapter must consume the exact accepted rollback capability before invoking it; an agent or user-facing workflow must not call the low-level API directly.

## Schema and lifecycle reminders

- `okm: timeless | dated | pointer`
- `okm=dated -> valid_until`
- `okm=pointer -> body wikilink`
- `status=archived -> 40-Archive/`
- `kind=plan -> 40-Archive/plans/ or .superpowers/`
- Hard constraints block. Routing, consolidation, supersession, and archive proposals are advisory by default.

## Second-brain maintenance

Freshness and supersedes scans are read-only proposals. A supersedes plan may
add reciprocal metadata links, but it never changes status, moves a file, or
deletes an old note by itself. Review the exact operations, accept the current
manifest, consume the lifecycle capability, apply, and verify. No automatic
merge, automatic archive, automatic deletion, or automatic reorder is allowed.

Maintenance rhythm:

- each write: route, validate, and record the policy/snapshot digest;
- each recall: refresh freshness, conflicts, and gaps in the evidence packet;
- daily or per session: show a small prioritized read-only queue;
- weekly: accept only high-value maintenance manifests after review;
- monthly: review repeated ambiguity and ignored warnings.

The queue is a proposal surface only. Conflict, supersede, archive, and policy
source-drift items require explicit confirmation and never apply themselves.
If a shared snapshot is `partial` or `failed`, report the evidence gap and
re-run a bounded diagnostic before proposing a formal operation. Snapshot
status never grants authorization.

## Boundaries

- no direct maintenance writes
- delete is unsupported
- no implicit reorder
- no implicit archive
- no unreviewed cross-PARA move
- report and Stop behavior are read-only unless a separate accepted manifest authorizes exact targets
- `OBSIDIAN_BYPASS_SKILL=1` is audited with reason, actor, target, and timestamp; `bypass logging fails -> deny`
