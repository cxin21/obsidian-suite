# Obsidian Suite Full Migration Design

**Date:** 2026-07-31  
**Status:** Approved design; implementation pending  
**Repository:** `C:\Users\11245\.claude\plugins\obsidian-suite`

## 1. Objective

Complete the migration of `obsidian-suite` from its Phase 1/partial Phase 2 state into a self-contained, testable Claude Code plugin. The finished plugin must provide four functional skills, deterministic note creation, a complete hook lifecycle, strict enforcement that formal vault notes are written only through `obsidian-suite:writing`, and verified behavior against an isolated area of the real vault.

The work must not modify existing business notes. It must not read, copy, or expose credential values. The known plaintext-credential risk in the global settings file is recorded but excluded from this implementation scope by user decision.

## 2. Current-State Findings

The editable source repository is `C:\Users\11245\.claude\plugins\obsidian-suite`. The runtime-loaded cache and GitHub `main` remain on the Phase 1 STUB version, while the local repository contains a partial Phase 2 commit. Consequently, the currently loaded skills only return STUB notices.

The existing local Phase 2 content migrated most skill prose but omitted the deterministic `obsidian-write/scripts/bootstrap.sh` behavior and five lifecycle hooks. The loaded guard is a pass-through placeholder. The local guard also relies on path substring checks that do not reliably recognize Windows backslash paths and may later block the plugin's own artifact files. There are no automated tests, CI workflows, or executable verification entry points.

## 3. Chosen Approach

Use a self-contained plugin architecture. The plugin repository becomes the sole implementation source for Obsidian automation. Legacy skills and hooks remain available only as migration evidence until parity is proven; they are not runtime dependencies.

Rejected alternatives:

- Keeping the plugin as a router over legacy skills would preserve two sources of truth and prevent independent distribution.
- Combining all behaviors into one orchestrator would couple incompatible lifecycle events and increase the failure radius.

Development uses a local marketplace or development source so changes can be tested before publishing. GitHub and the plugin cache are not used as the edit-test loop. No commit or push occurs without explicit user authorization.

## 4. Architectural Principles

1. Skills make semantic decisions.
2. Deterministic scripts enforce paths, dates, YAML, hashes, and atomic file operations.
3. Hooks enforce policy and emit structured lifecycle events; they do not perform model-dependent classification.
4. Formal notes and machine artifacts use separate schemas and authorization types.
5. Vault path checks use canonical path containment, not string matching.
6. Formal vault writes fail closed when authorization or validation cannot be established.
7. Existing notes are never overwritten, moved, merged, or deleted without an explicit controlled operation.

## 5. Components

### 5.1 `obsidian-suite:writing`

This is the only entry point for creating formal vault Markdown notes.

It accepts a title, body, tags, source, note type, and optional destination intent. It decides the semantic metadata and destination, invokes the deterministic writer to construct normalized content and a one-time authorization ticket, and performs the final write through Claude Code so the normal hook and audit path remains active.

Formal-note frontmatter must contain at least:

```yaml
---
title: Example title
created: 2026-07-31
updated: 2026-07-31
tags:
  - example
source: conversation
status: draft
okm: dated
valid_until: 2026-10-29
confidence: medium
written_by: obsidian-suite:writing
---
```

Dates, YAML encoding, filename normalization, conflict handling, and validation are deterministic. A same-name file is not overwritten by default.

### 5.2 `obsidian-suite:lifecycle`

Lifecycle remains a routing skill with three bounded operations.

#### Classify

Classify reads the new note's metadata and a bounded amount of body text. High-confidence results may produce a controlled move proposal; low-confidence results go to `pending_review`. Every result records source path, proposed target, rationale, and confidence.

Automatic hooks request classification but do not silently move notes. A move requires the lifecycle operation to validate that the source hash is unchanged and the target does not exist.

#### Consolidate

Consolidate identifies related or duplicate notes and generates a merge plan. It does not delete or overwrite source notes automatically. Plans preserve source links and explain the proposed canonical result.

#### Report

Report summarizes Inbox load, pending review, expired notes, unresolved decisions, and link gaps. Reports are machine artifacts, not formal knowledge notes, and are excluded from ordinary PARA classification.

### 5.3 `obsidian-suite:link`

Link searches titles, tags, explicit entities, and existing wikilinks to produce ranked candidates with rationale and confidence. It writes a link-suggestion artifact and does not modify the target note by default. Confirmed insertions use a controlled update flow with source-hash conflict detection.

### 5.4 `obsidian-suite:kepano-tools`

This skill is a pure routing hub over the installed official skills:

- HTML cleanup and conversion → `obsidian:defuddle`
- Canvas JSON → `obsidian:json-canvas`
- Bases YAML → `obsidian:obsidian-bases`
- Vault CLI operations → `obsidian:obsidian-cli`
- Obsidian Markdown → `obsidian:obsidian-markdown`

It does not duplicate their implementation or create an alternate lifecycle system.

### 5.5 Deterministic Writer

The legacy shell writer is replaced by a Python implementation for reliable Windows path behavior and shared validation. It provides:

- normalized formal-note and artifact schemas;
- Unicode-safe filename normalization;
- YAML-safe values;
- date and validity calculations;
- dry-run output;
- same-name conflict detection;
- temporary-file and atomic-replace support for controlled updates;
- structured JSON results;
- generation of one-time authorization tickets.

The writer generates content and authorization. The final formal write still goes through Claude Code `Write`, allowing the guard and PostToolUse lifecycle to execute.

### 5.6 Hook Layer

The plugin owns all Obsidian-related hooks after migration.

| Event | Responsibility |
|---|---|
| `PreToolUse:Write` | Reject unauthorized formal-note and artifact writes inside the vault |
| `PostToolUse:Write` | Emit classification and link-analysis context after a successful formal-note write |
| `PostToolUse:Edit` | Remind when critical rules or configuration change without a matching decision note |
| `PreCompact` | Surface important unsaved decisions before context compaction |
| `Stop` | Check critical-change decision coverage and summarize lifecycle backlog; block only when the documented hard condition is met |

Hooks return structured diagnostics and keep model-dependent logic in skills.

## 6. Write Authorization Protocol

A formal note cannot be authorized merely by including `okm:` or `written_by:`. Those fields are content metadata, not proof that the approved workflow ran.

The writing flow is:

1. The writing skill selects metadata and destination intent.
2. The deterministic writer normalizes the target relative to the configured canonical vault root.
3. The writer creates the complete content and computes its SHA-256.
4. The writer issues a short-lived ticket bound to the canonical target path, complete content hash, artifact/formal-note type, and a single use.
5. Claude Code `Write` submits the generated content.
6. The PreToolUse guard validates and atomically consumes the ticket.
7. A matching PostToolUse event emits lifecycle context.

A missing, expired, reused, path-mismatched, or content-mismatched ticket is rejected. Formal-note and artifact tickets are not interchangeable. Ticket files are stored outside the vault in plugin state with owner-only permissions where supported and contain no note body.

## 7. Path and Schema Security

All components share a canonical path module that:

- accepts Windows backslashes and POSIX slashes;
- compares Windows paths case-insensitively;
- resolves `.` and `..` components;
- resolves the existing parent before checking containment for a new file;
- rejects path traversal and symlink escape;
- identifies `.obsidian` internal files separately;
- uses a configured canonical vault root rather than a directory-name substring.

Formal-note validation parses only the leading YAML frontmatter block. An `okm:` string in the body, code fence, or later YAML block is not valid metadata.

Machine artifacts use frontmatter such as:

```yaml
---
artifact: obsidian-suite
kind: link-suggestions
target: 00-Inbox/unprocessed/example.md
created: 2026-07-31
---
```

Artifacts require an artifact ticket and are never allowed by an expanding path-prefix whitelist.

## 8. Failure and Recovery Behavior

| Condition | Result |
|---|---|
| Formal vault Markdown without a valid ticket | Block |
| Ticket path or hash mismatch | Block |
| Expired or consumed ticket | Block |
| Invalid formal-note schema | Block |
| Known artifact with wrong ticket type | Block |
| Non-vault file | Allow |
| `.obsidian` internal configuration | Allow as a separate internal-file category |
| Unable to determine containment for a probable vault write | Block with diagnosis |
| Hook failure during a formal vault write | Fail closed |
| Hook failure for a confirmed non-vault write | Do not interfere |

Every block includes an actionable recovery message and a stable diagnostic code. Prefixes are:

- `OSW-*` for writing and guard;
- `OSL-*` for lifecycle;
- `OSK-*` for links;
- `OSP-*` for plugin loading and deployment.

Logs may contain timestamp, hook name, result, vault-relative target, diagnostic code, and a short hash prefix. They must not contain note bodies, credentials, complete headers, or sensitive conversation text.

## 9. Legacy Retirement and Deployment

The migration must reconcile:

- legacy global hook registrations;
- plugin source hooks;
- runtime cache hooks.

After parity is verified, plugin hooks become the sole Obsidian automation source. Any global hook changes must use the `update-config` workflow rather than directly editing sensitive settings files. Broken legacy registrations are removed through that workflow.

The hidden `.backup-obsidian-suite` directory remains untouched until parity evidence exists. A later, explicitly approved cleanup may archive its relevant contents into repository history and remove the runtime duplicate. Duplicate local copies of the five official Obsidian skills are similarly reported and retired only through an approved cleanup operation.

Development testing uses the local source, not edited cache files. Publication and cache refresh occur only after all source, contract, and live tests pass and the user explicitly authorizes commit and push.

## 10. Test Strategy

### 10.1 Static and Unit Tests

Guard tests cover:

- forward-slash and backslash Windows paths;
- path case differences;
- non-vault paths;
- `.obsidian` paths;
- formal notes and artifacts;
- path traversal and symlink escape;
- a body-only `okm:` string;
- missing, expired, reused, path-mismatched, and hash-mismatched tickets;
- malformed hook JSON;
- fail-closed behavior.

Writer tests cover:

- formal-note and artifact schemas;
- YAML special characters;
- Chinese and Unicode titles;
- invalid filename characters;
- same-name conflicts;
- dry-run behavior;
- atomic updates;
- concurrent source-hash conflicts;
- validity dates;
- ticket creation and consumption.

### 10.2 Hook Contract Tests

Realistic stdin fixtures cover:

- `PreToolUse:Write`;
- `PostToolUse:Write`;
- `PostToolUse:Edit`;
- `PreCompact`;
- `Stop`.

Tests verify JSON contracts, block decisions, matchers, `py -3` invocation on Windows, timeouts, missing scripts, and the absence of dangling hook references.

### 10.3 Skill Scenario Tests

`writing` scenarios include a Chinese note, YAML-special title, same-name conflict, direct Write bypass, forged metadata, ticket replay, and post-authorization content mutation.

`lifecycle` scenarios include high- and low-confidence classification, occupied targets, merge-plan generation, Stop with and without a required decision note, and report aggregation.

`link` scenarios include clear related notes, same-name/different-meaning notes, existing links, no candidates, target-bound artifacts, and proof that the target body remains unchanged.

`kepano-tools` scenarios verify all five routes and verify that the hub does not duplicate the downstream implementations.

### 10.4 Real Runtime Tests

Live tests use a unique run ID under an isolated real-vault test area. The test harness records every created path and deletes only files carrying that run ID and test marker.

The sequence is:

1. Confirm the local development plugin source is the loaded version.
2. Verify direct formal-note Write is rejected by the real guard.
3. Verify the writing skill authorizes and creates a formal note.
4. Verify the PostToolUse lifecycle context appears.
5. Exercise classify and verify its proposal or pending-review artifact.
6. Exercise link and verify its suggestion artifact.
7. Exercise consolidate and report artifacts.
8. Test the Stop gate against isolated critical-change fixtures, never production settings.
9. Reload or restart Claude Code and repeat the core smoke test.
10. Remove only run-owned test artifacts and verify no existing note changed.

Evidence includes test cases, command outputs, hook inputs and outputs, generated path lists, frontmatter summaries, pre/post git status, and failure/fix records. Evidence excludes note bodies and sensitive configuration values.

## 11. Acceptance Criteria

The migration is complete only when:

- none of the four suite skills reports STUB status;
- every legacy behavior has an explicit migrated, replaced, or intentionally retired mapping;
- required lifecycle hooks are registered inside the plugin;
- no registered hook points to a missing script;
- Windows path tests pass;
- an unauthorized real formal-note write is demonstrably blocked;
- an authorized writing-skill write succeeds in the isolated real vault area;
- lifecycle, link, and artifact flows succeed end to end;
- all unit and hook contract tests pass;
- executable Python coverage is at least 80%;
- local development loading and post-reload smoke tests pass;
- no existing business note is modified;
- known plaintext credentials are reported without reading, exposing, or changing their values;
- no commit, push, or publication occurs without explicit user authorization.

## 12. Implementation Scope

Included:

- four functional skills;
- shared Python modules and deterministic writer;
- complete plugin hook registration and scripts;
- tests, fixtures, coverage, and CI-ready commands;
- documentation and migration mapping;
- local-development installation path;
- isolated real-vault verification;
- first-principles review and focused fixes discovered during testing.

Excluded:

- rotating or migrating credentials;
- modifying existing business notes;
- automatic deletion of legacy backups;
- automatic publication, commit, or push;
- unrelated refactoring of global Claude Code configuration.
