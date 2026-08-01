---
name: obsidian-suite:kepano-tools
description: "Hub for 5 kepano tools (defuddle / json-canvas / obsidian-bases / obsidian-cli / obsidian-markdown). Pure routing layer; no executable logic. Routes by user intent to the underlying kepano tool. Loads via the obsidian plugin (kepano/obsidian-skills)."
---

# obsidian-suite:kepano-tools

**Pure routing hub.** No executable logic. When the user says or types
something that maps to one of the five underlying ``obsidian:*``
skills, this hub surfaces an instruction to invoke that skill. The
hub never imports, executes, or shadows the underlying tool.

The five tools are provided by the
`obsidian@obsidian-skills` plugin (already enabled in
`~/.claude/settings.json`); this hub is the unified entry point.

---

## §1 No-implementation clause

The hub contains **zero executable logic** that overlaps with the
five downstream skills. Specifically:

- **No Python import** of `defuddle`, `json_canvas`,
  `obsidian_bases`, `obsidian_cli`, or `obsidian_markdown`. The
  facade module `hooks/lib/kepano_prose.py` exposes a
  `forbidden_imports_present()` guard that the scenario suite runs
  on every test; if the guard returns a non-empty tuple, the test
  fails.
- **No Python module** under `hooks/lib/` whose stem matches one of
  the five tools (case-insensitive prefix match). The
  `test_no_duplicate_implementation_files` scenario scans
  `hooks/lib/*.py` and rejects any offender.
- **No side effects.** The hub never reads, writes, or mutates
  vault content; the only output is an instruction string the
  operator passes to the underlying `obsidian:*` skill.

---

## §2 Routing matrix

The hub's routing table is exhaustive: five rows, one per kepano
tool. A user phrase matches a row when **any** of its keywords
appears as a case-insensitive substring. The match is unique when
exactly one row fires; otherwise the hub prompts the operator.

| User intent (sample phrase) | Routed to | Underlying skill |
|---|---|---|
| 把网页转成 Markdown / 读网页 / 提取 HTML 内容 | HTML→Markdown conversion | `obsidian:defuddle` |
| Obsidian canvas / .canvas / 画板 / 思维导图 / 流程图 | JSON Canvas file editing | `obsidian:json-canvas` |
| Obsidian Bases / .base / 数据库视图 / 表格视图 / filter / formula | Obsidian Bases (`.base`) editing | `obsidian:obsidian-bases` |
| Obsidian CLI / obsidian 命令行 / 跑 obsidian 命令 | Vault CLI operations | `obsidian:obsidian-cli` |
| Obsidian flavored markdown / wikilink / callout / frontmatter / Obsidian 笔记语法 | Obsidian-flavored Markdown | `obsidian:obsidian-markdown` |

When a phrase matches **exactly one** row, the hub emits the
unique-match instruction:

> obsidian-suite:kepano-tools: routing to `obsidian:<skill>`
> (kind: <kind>). Invoke the underlying skill — this hub does
> not duplicate `obsidian:<skill>`'s implementation. Sample
> trigger phrase: "<sample>".

The operator passes that instruction to Claude Code's skill
invocation, which routes to the underlying `obsidian:*` plugin
skill.

---

## §3 Ambiguous input → prompt the user

When a phrase matches **more than one** row, the hub refuses to
guess. The instruction lists every candidate skill so the operator
can disambiguate:

> obsidian-suite:kepano-tools: ambiguous intent. The phrase
> '<phrase>' matched N routes: `obsidian:<a>` (kind_a),
> `obsidian:<b>` (kind_b), .... Please pick one.

Diagnostic: `OSK-201`.

---

## §4 Unknown intent → fall through with diagnostic

When a phrase matches **no** row, the hub falls through with a
diagnostic explaining what was attempted and listing the available
skills so the operator can reformulate:

> obsidian-suite:kepano-tools: unknown intent. The phrase
> '<phrase>' did not match any route. Available skills:
> `obsidian:defuddle` (html), `obsidian:json-canvas` (canvas),
> `obsidian:obsidian-bases` (bases), `obsidian:obsidian-cli`
> (vault_cli), `obsidian:obsidian-markdown` (markdown).

Diagnostic: `OSK-202`.

---

## §5 Failure codes

| Code | Meaning | Trigger |
|---|---|---|
| `OSK-201` | Ambiguous intent | Phrase matches >1 route rows. Hub surfaces all candidates; operator picks one. |
| `OSK-202` | Unknown intent | Phrase matches 0 route rows. Hub surfaces the available skills so the operator can reformulate. |

These are the only two diagnostic codes owned by this hub.

---

## §6 Implementation surface

- `hooks/lib/kepano_prose.py::ROUTE_TABLE` — the locked routing
  matrix (5 entries, one per kepano tool).
- `hooks/lib/kepano_prose.py::route_intent(phrase)` — match a phrase;
  returns a `RouteMatch` with the unique-match instruction, the
  ambiguous prompt, or the unknown diagnostic.
- `hooks/lib/kepano_prose.py::route_ambiguous(phrase, candidates)` —
  build the ambiguous prompt (also called directly by tests).
- `hooks/lib/kepano_prose.py::route_unknown(phrase)` — build the
  unknown diagnostic (also called directly by tests).
- `hooks/lib/kepano_prose.py::forbidden_imports_present()` — the
  no-implementation guard. Returns the subset of forbidden names
  present in the facade module's globals. Tests assert the tuple is
  empty.

---

## §7 Anti-patterns (hard bans)

- ❌ **Do not import or re-implement the underlying tools.** This
  hub is routing only. If the underlying skill changes its behavior,
  this hub re-routes without modification.
- ❌ **Do not cache or memoize intent matches.** Each user request is
  re-routed; the routing matrix is the single source of truth.
- ❌ **Do not silently fall through on unknown input.** Always emit
  the `OSK-202` diagnostic and the available skills list.
- ❌ **Do not silently pick on ambiguous input.** Always emit the
  `OSK-201` diagnostic and the candidate list.