---
name: obsidian-suite:link
description: "新笔记写入后自动找应 backlink 的已有笔记. Ranked candidate suggestions with rationale + confidence. Migrated from obsidian-link."
trigger: PostToolUse:Write hook（vault 路径 + classify 完成后）
---

# obsidian-suite:link

**Ranked candidate suggestions.** Never edits the target by default.
The skill writes an artifact to
`00-Inbox/processed/.link-suggestions-YYYY-MM-DD-<slug>.md`; the
operator approves insertions separately through a controlled-update
flow that pins the source SHA.

---

## §1 Trigger

- **PostToolUse:Write hook** (`OSL-001` reminder) — fires after
  `obsidian-suite:lifecycle` classifies a new vault note (a formal
  note landed in a PARA bucket; the lifecycle op surfaces this skill
  via `link_invoked: true` in the post-write payload).
- User prompt: "find backlinks for X" / "link this note".

---

## §2 Inputs

- Frontmatter fields: `title`, `tags`, `summary`.
- Body excerpt: **first 200 lines** (long bodies are streamed; the
  matcher never reads past the excerpt).
- Existing wikilinks in the body (used to **exclude** candidates the
  source already links to).
- Vault graph: `30-Resources/`, `20-Areas/`, `10-Projects/` notes
  available for matching.

---

## §3 Output artifact

Path: `00-Inbox/processed/.link-suggestions-YYYY-MM-DD-<slug>.md`.

The artifact is **bound to a single vault-relative target** (the
source note whose backlinks are being suggested). Two parallel runs
cannot collide on the same artifact path; the slug is the basename
of the target.

Frontmatter schema (locked):

```yaml
---
artifact: obsidian-suite
kind: link-suggestions
target: 00-Inbox/unprocessed/note.md
created: 2026-07-31
---
```

Body schema (one bullet per ranked candidate):

```markdown
- target: 30-Resources/canonical.md (confidence=0.91)
  rationale: matches scope and tags
- target: 30-Resources/loose-match.md (confidence=0.55)
  rationale: tag overlap only
```

When there are **no candidates**, the body still renders with an
explanation comment so the operator does not have to guess why:

```markdown
<!-- OSK-101: vault has no related notes -->
vault has no related notes
```

---

## §4 Confirmation flow

The artifact **never modifies the target** by default. Operator
approval goes through a controlled-update path:

1. Operator inspects `00-Inbox/processed/.link-suggestions-*.md` and
   picks one or more suggestions.
2. Operator invokes `obsidian-suite:link apply <suggestion-file>`
   (or the equivalent UI affordance).
3. The apply path computes the source file's SHA-256 and compares it
   to the `source_sha256` recorded on the suggestion (or, when the
   suggestion is artifact-only, the SHA baked at suggestion time).
4. **On SHA match** — the apply path issues a `kind: link-update`
   ticket bound to the source SHA via
   `hooks/lib/writer.py::build(...)` (P4 writer). The PreToolUse:Write
   guard verifies the SHA at consume time.
5. **On SHA mismatch** — the apply path raises `OSK-102` (and the
   PreToolUse:Write guard surfaces it as a deny). The operator must
   re-run the link skill to refresh the source SHA.

The SHA check is the same defense-in-depth that P5 used for the
`obsidian-suite:writing` ticket — both skills reuse
`hooks.lib.writer.WriterError` (`OSW-401`) and the
`source_sha256`/`patch_sha256` fields from the ticket envelope.

---

## §5 Ranking rules

1. **Filter by `min_confidence`.** Default floor: ``0.50``.
2. **Exclude existing wikilinks.** A candidate whose target already
   appears as a wikilink in the source body is dropped.
3. **Same-name-different-meaning excluded.** When two candidates
   share a stem but target different files (e.g.
   `anvil-forge.md` vs `anvil-software.md`), only the highest-
   confidence match survives unless both clear the
   ``min_confidence`` floor and the operator explicitly approves
   the ambiguity.
4. **Dedupe.** Same target, multiple candidates → keep the highest-
   confidence one.
5. **Sort.** Descending by `confidence`. Stable on ties.

---

## §6 Failure codes

| Code | Meaning |
|---|---|
| `OSK-101` | No candidates + missing explanation. Hard fail: an empty artifact MUST carry an explanation so the operator does not have to guess. |
| `OSK-102` | Source-hash mismatch on controlled update. The apply path refuses to write; the operator must re-run the link skill to refresh the SHA. |
| `OSW-401` | Re-used from `hooks.lib.writer`; raised when the controlled-update ticket's `source_sha256` no longer matches the file. |

---

## §7 Implementation surface

- `hooks/lib/link_prose.py::build_link_suggestions_artifact` — the
  candidate pipeline (rank / filter / dedupe) plus the empty-artifact
  explanation guard.
- `hooks/lib/link_prose.py::render_link_suggestions` — render the
  artifact.
- `hooks/lib/link_prose.py::artifact_path_for` — vault-relative path
  resolver (matches the canonical artifact filename pattern in
  `hooks.lib.canonical_path.ARTIFACT_FILENAME_PATTERNS`).
- `hooks/lib/link_prose.py::extract_existing_wikilink_targets` —
  parse existing wikilinks from the source body.
- `hooks/lib/link_prose.py::controlled_update_check` — the SHA
  verifier on the apply path (raises `OSK-102` on mismatch).

---

## §8 Anti-patterns (hard bans)

- ❌ **Never edit the target by default.** The skill emits an
  artifact; the operator (or the controlled-update flow with a
  matching source SHA) applies it.
- ❌ **No silent `pending_review` move.** If ranking produces
  nothing, the artifact still renders with an explanation; the
  source stays in place.
- ❌ **No more than 5 suggestions per run.** Hard cap enforced by
  `hooks/lib/link_prose.py::rank_candidates`; lower `min_confidence`
  does not bypass the cap.
- ❌ **No proactive notification.** The skill never pings the
  operator; the artifact path is the only side effect.