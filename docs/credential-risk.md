# Credential Risk (Out of Scope)

During the project context review, the global Claude Code settings file was observed to contain plaintext credential values (e.g., `ANTHROPIC_AUTH_TOKEN`, `WECHAT_API_KEY`).

## User Decision

Per the user's explicit choice during requirement gathering, this risk is **recorded but excluded from the obsidian-suite full migration scope**. The plugin must NOT read, expose, rotate, migrate, or otherwise touch those values.

## Plugin Posture

- No diagnostic code references credential values.
- No log line writes credential values.
- No fixture embeds real tokens.
- No test path opens `~/.claude/settings.json` for reads.
- No command string in `hooks/hooks.json` carries env values from that file.

## Recommended Future Action (separate task, requires user authorization)

- Rotate the exposed credentials.
- Migrate sensitive env values to `~/.claude/settings.local.json` via the `update-config` skill.
- Add a `git status` / `pre-commit` check that fails when env values are committed.

## Verification

A quick confirmation that no plugin code references the credentials:

```bash
grep -rE "ANTHROPIC_AUTH_TOKEN|WECHAT_API_KEY" hooks tests docs skills || echo "no matches"
```

Expected: `no matches`.

If matches appear, treat them as a regression and remove.