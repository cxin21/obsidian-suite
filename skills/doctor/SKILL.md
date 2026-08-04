---
name: doctor
description: "Read-only obsidian-suite installation, VaultContext, PolicyContract, snapshot, state, and transaction diagnosis."
---

# obsidian-suite:doctor

Run the diagnostic from the plugin root:

```powershell
python hooks/doctor.py
```

Doctor never creates a Vault policy, source projection, state record, backup,
index, note, or manifest. It reports whether a fresh install is in
`needs_setup`, `policy_missing`, `policy_invalid`, `projection_drift`,
`capture_only`, or `ready` mode and gives the next safe action.

Treat `partial`, `stale`, `failed`, and `effect_unknown` as evidence gaps.
They are not authorization to write or to call a result canonical.
