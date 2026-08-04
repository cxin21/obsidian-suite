---
name: recall
description: Read-only recall of canonical and related Vault notes with freshness, conflict, and gap metadata.
---

# Recall

Use recall before answering a task that depends on prior Vault knowledge. Start with INDEX.md and MOC notes, then return a bounded evidence packet:

- canonical: the highest-confidence current notes;
- related: supporting notes with visible ranking reasons;
- freshness: stale or invalid dated knowledge;
- conflicts: explicit contradictory or supersession signals;
- historical: stale, archived, superseded, or otherwise non-current evidence kept visible without promoting it;
- gaps: missing context or missing canonical evidence.

The read budget is 3–8 notes: start with INDEX/MOC evidence, then open only the bounded canonical and related set needed for the task. Recall is read-only and never inserts links, moves, archives, deletes, merges, or rewrites notes. Any maintenance proposal must be accepted separately and converted into a capability-scoped governance manifest before application.

The four-quadrant context is query/event metadata, not note frontmatter. If target, background, deliverable, and boundary are already supplied, treat the query as 共同已知 and do not repeat clarification.

Every evidence item exposes path, title, kind, owner, score, ranking reasons, reason_codes, content hash, validation/route/authority status, freshness_status, and policy version/digest. Answers relying on Vault knowledge must cite the canonical path, authority status, freshness result, conflicts, gaps, and ranking reasons. Link suggestions are capped at 5. Snapshot digests and stable path tie-breaks make repeated recalls auditable.

Snapshot execution is bounded and may return `complete`, `partial`, or `failed`.
Treat `partial`, `failed`, stale cache evidence, and `effect_unknown` as gaps;
never promote incomplete evidence to canonical truth or use it as write
authorization.

When canonical evidence is empty, report the `canonical` gap instead of fabricating a conclusion. Policy-source drift remains visible in `policy_status` and gaps. Historical evidence may be shown for context, but it is never silently presented as current canonical truth.

## Operating loop

Proposal → review → accept → apply → verify is mandatory for maintenance.
Freshness, supersedes, MOC, and link changes remain advisory until the user
accepts the exact operation in a current governance manifest. A rejected
operation (for example, an unresolved target or unsafe path) is reported with
its reason and is not silently repaired. No automatic merge, archive, deletion,
or reorder is allowed.

End-to-end recall example: parse “Recall the previous decision”, read INDEX/MOC
first, return canonical/related evidence with ranking reasons, then inspect
freshness, conflicts, and gaps before answering. The benchmark release gates
are 90% Top-3 canonical accuracy, 85% link precision, and 95% freshness
detection with zero vault writes.
