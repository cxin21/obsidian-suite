# Local Development — Loading the Plugin from a Local Source

> Audience: contributors iterating on this plugin without pushing to GitHub.
> Scope: how to register a local checkout as a Claude Code marketplace,
> confirm Claude Code is actually loading your edits, and avoid the
> classic "I edited the cache and lost it on the next update" trap.

This document is **load-only**: it does not run any vault operation. It
is paired with `scripts/check_loaded_version.py`, a static helper that
prints source vs cache `plugin.json` so you can sanity-check what
Claude Code has actually loaded.

---

## 1. Why this exists

`obsidian-suite` is normally installed from the GitHub-hosted
marketplace `cxin21/obsidian-suite`. While iterating locally you want
Claude Code to pick up edits from your checkout — not from
`~/.claude/plugins/cache/obsidian-suite-marketplace/obsidian-suite/<version>/`,
which is a **snapshot** that only refreshes when the marketplace
publishes a new release.

The fix is to register your checkout directly as a marketplace. Claude
Code then copies the files into a cache directory under a version you
control, and your edits are picked up after a clean restart.

---

## 2. Register the plugin source via a local `marketplace.json`

Claude Code reads every directory under
`~/.claude/plugins/marketplace-cache/` as a marketplace candidate. To
point Claude Code at a local checkout, drop a `marketplace.json` (with
a matching `plugin.json` next to it) into a directory under that cache
root, and set `source: "./"` so Claude Code treats the parent directory
as the plugin source.

### 2.1 One-time layout

Pick any name; the convention here is `obsidian-suite-local`. Create
the directory:

```bash
mkdir -p ~/.claude/plugins/marketplace-cache/obsidian-suite-local/.claude-plugin
```

### 2.2 Drop a `marketplace.json` and `plugin.json`

`~/.claude/plugins/marketplace-cache/obsidian-suite-local/.claude-plugin/marketplace.json`:

```json
{
  "name": "obsidian-suite-local",
  "owner": { "name": "local-dev" },
  "plugins": [
    {
      "name": "obsidian-suite",
      "source": "./",
      "description": "Local dev copy of obsidian-suite",
      "version": "0.1.0"
    }
  ]
}
```

`~/.claude/plugins/marketplace-cache/obsidian-suite-local/.claude-plugin/plugin.json`:

```json
{
  "name": "obsidian-suite",
  "version": "0.1.0",
  "description": "Unified Obsidian vault management: 4 sub-skills (writing / lifecycle / link / kepano-tools) + 1 hub hook (pre-write-guard).",
  "author": { "name": "local-dev" },
  "repository": "file:///<absolute-path-to-this-checkout>",
  "license": "MIT"
}
```

> **Important**: bump `version` in **both** files whenever you want
> Claude Code to invalidate the cached snapshot. Claude Code keys
> `<plugin>/<marketplace>/<version>` on this string; identical
> `version` means it will reuse the cached copy and silently ignore
> your edits.

### 2.3 Tell Claude Code to install it

In `~/.claude/settings.json` (or a project-scoped
`.claude/settings.local.json`):

```json
{
  "extraKnownMarketplaces": {
    "obsidian-suite-local": {
      "source": {
        "source": "local",
        "path": "C:/Users/11245/.claude/plugins/marketplace-cache/obsidian-suite-local"
      }
    }
  },
  "enabledPlugins": {
    "obsidian-suite@obsidian-suite-local": true
  }
}
```

The `path` must be the **absolute path** of the marketplace directory
you created in §2.1. If you registered under a different marketplace
name in §2.2, replace both occurrences (`obsidian-suite-local` ↔
your name).

### 2.4 Clean restart

Quit Claude Code fully (closing the terminal session, not just `/clear`)
and relaunch. The first boot after a version bump will copy the
contents of `marketplace-cache/obsidian-suite-local/` into
`~/.claude/plugins/cache/<marketplace-name>/<plugin-name>/<version>/`.

---

## 3. Confirm what was actually loaded

The whole point of local dev is that you can see whether Claude Code
picked up your latest edit. There are two sources of truth and they
**must agree**:

| What | Where | Who writes it |
|---|---|---|
| **Source** | `marketplace-cache/obsidian-suite-local/.claude-plugin/plugin.json` | you |
| **Cache** | `~/.claude/plugins/cache/obsidian-suite-local/obsidian-suite/<version>/.claude-plugin/plugin.json` | Claude Code on boot |

### 3.1 Read the cache after a clean restart

```bash
ls ~/.claude/plugins/cache/obsidian-suite-local/obsidian-suite/
```

You should see exactly one `<version>` directory, matching the
`version` you wrote in §2.2. If you see an older version, Claude Code
did not pick up your bump — go back to §2.2 and verify both files
match.

```bash
cat ~/.claude/plugins/cache/obsidian-suite-local/obsidian-suite/<version>/.claude-plugin/plugin.json
```

Compare `version` and `description` to the source. If they differ,
something went wrong (stale cache, partial copy, wrong marketplace
name).

### 3.2 Or run the helper

```bash
python scripts/check_loaded_version.py
```

The helper reads the source `plugin.json` from the repo, scans the
cache for matching version directories, and prints:

- source `version` + `description`
- cache `version` + `description` (if any), or a clear
  `cache not loaded` message
- a verdict line (`MATCH` / `MISMATCH` / `CACHE_NOT_LOADED`)

Use it after every version bump.

---

## 4. Do **not** edit the cache directly

`~/.claude/plugins/cache/<plugin>/<version>/` is a **snapshot**, not a
working copy. Editing it looks like it works — the hook picks up your
change on the very next call — but the next marketplace sync or plugin
update overwrites the snapshot and your edit is silently lost.

> ⚠️ **Cache edits are overwritten by updates.** This is a
> load-bearing rule. See the persistent operator note
> `plugin-cache-edits-overwritten` for the full incident history (the
> 2026-07-07 ECC `pre-compact.js` incident and the alternatives: user
> overlays, fork the plugin, wrapper hooks).

**Workflow rule**:

- Make your edits in the **source** directory under
  `marketplace-cache/<your-name>/` (or in the repo working tree).
- Bump `version` if you changed `plugin.json` itself.
- Clean-restart Claude Code.
- Use `scripts/check_loaded_version.py` to confirm the cache matches.

If you ever find yourself `Edit`ing a file under
`~/.claude/plugins/cache/`, **stop** and copy the change into the
source first.

---

## 5. Bypass the strict guard (`OBSIDIAN_BYPASS_SKILL=1`)

`hooks/hooks.json` registers `pre-write-guard.py` on `PreToolUse:Write`
and `PreToolUse:Edit`. It denies any vault write that is not routed
through `obsidian-suite:writing` and backed by a valid ticket.

The bypass:

- Setting `OBSIDIAN_BYPASS_SKILL=1` in the environment (e.g. in
  `settings.local.json`'s `env` block, or by `export`-ing it before
  launching Claude Code) instructs the guard to echo stdin and allow
  the write through.
- **This is an intentional escape hatch for explicit user
  authorization only.** Do not set it as a default; do not set it to
  unblock a routine workflow; do not enable it because the guard
  rejected a one-off Write — fix the workflow instead.
- The global CLAUDE.md makes this rule load-bearing: any Write into
  the vault that bypasses the guard without explicit user
  authorization is treated as a hook violation.

If you must bypass for a debugging session, ask the user first, set
the env var for that session only, and unset it immediately after.

---

## 6. Quick reference

| Symptom | First check |
|---|---|
| `obsidian-suite:*` skill not found | Is the plugin enabled in `settings.json`? Restart after every change to `enabledPlugins`. |
| Edits to source are not picked up | Did you bump `version` in **both** `plugin.json` and `marketplace.json`? Did you clean-restart? |
| Cache `plugin.json` differs from source | Stop editing the cache. Re-bump version, restart, re-run `check_loaded_version.py`. |
| PreToolUse denied a legitimate Write | Is the ticket valid? Did the source file drift? Use `obsidian-suite:writing` for the write. |
| Need to bypass the guard | Confirm with user, set `OBSIDIAN_BYPASS_SKILL=1` for the session only. |

---

## 7. Related files

- `scripts/check_loaded_version.py` — static helper for §3.2.
- `hooks/pre_write_guard.py` — the strict guard; reads
  `OBSIDIAN_BYPASS_SKILL`.
- `hooks/hooks.json` — registers the guard on `PreToolUse:Write|Edit`.
- `~/.claude/plugins/marketplace-cache/<your-marketplace>/.claude-plugin/marketplace.json` — your local marketplace manifest.
- `~/.claude/plugins/cache/<marketplace>/<plugin>/<version>/.claude-plugin/plugin.json` — the snapshot Claude Code actually loads.

---

## 8. Why this document does not touch the vault

The local-dev load procedure is purely about **which code Claude Code
runs**. It does not perform, mock, or assume any vault operation.
Pair it with the integration tests under `tests/contract/` and
`tests/scenario/` to actually exercise a vault write — those tests
create sandbox vaults under `tests/fixtures/vaults/` and never touch
the operator's real vault.