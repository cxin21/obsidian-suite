"""Read-only onboarding status for a newly installed obsidian-suite plugin."""

import config
import policy as governance_policy
from vault_context import resolve_vault_context


def _empty_status(status, errors=None, warnings=None):
    return {
        "ok": status == "ready",
        "status": status,
        "policy_version": None,
        "policy_digest": None,
        "source_path": None,
        "source_role": None,
        "errors": list(errors or []),
        "warnings": list(warnings or []),
        "read_only": True,
    }


def _vault_status(root):
    context = resolve_vault_context([root])
    if not context.root_abs or not context.exists:
        errors = ["vault_not_found"]
        errors.extend(context.ambiguity)
        return _empty_status("needs_setup", errors=sorted(set(errors), key=str.casefold))
    if not context.is_reparse_free or context.ambiguity:
        errors = list(context.ambiguity) or ["unsafe_vault_path"]
        return _empty_status("policy_invalid", errors=sorted(set(errors), key=str.casefold))

    contract = governance_policy.load_policy_contract(context)
    return {
        "ok": contract.status == "ready",
        "status": contract.status,
        "policy_version": contract.policy_version,
        "policy_digest": contract.policy_digest,
        "source_path": contract.source_path,
        "source_role": contract.source_role,
        "errors": list(contract.errors),
        "warnings": list(contract.warnings),
        "read_only": True,
    }


def _aggregate_status(statuses):
    ordered = ("needs_setup", "policy_invalid", "projection_drift", "policy_missing", "ready")
    for candidate in ordered:
        if any(status.get("status") == candidate for status in statuses):
            return candidate
    return "policy_invalid"


def inspect():
    """Return a deterministic, non-mutating first-run readiness summary."""
    roots = config.resolve_vaults()
    if not roots:
        return {
            "status": "needs_setup",
            "mode": "capture_only",
            "vault_count": 0,
            "formal_writes": "blocked",
            "source_errors": [],
            "warnings": [],
            "next_steps": [
                "Set OBSIDIAN_VAULT_PATH or start Claude Code from an Obsidian vault root.",
            ],
            "read_only": True,
        }

    statuses = [_vault_status(root) for root in roots]
    status = _aggregate_status(statuses)
    errors = sorted(
        {error for item in statuses for error in item.get("errors", [])},
        key=str.casefold,
    )
    warnings = sorted(
        {warning for item in statuses for warning in item.get("warnings", [])},
        key=str.casefold,
    )
    ready = status == "ready" and not errors
    if ready:
        next_steps = [
            "Use governed capture, recall, and reviewed maintenance workflows.",
        ]
    elif status == "policy_missing":
        next_steps = [
            "Add a Vault-owned docs/vault-policy.yaml; the bundled policy is diagnostic and Inbox-only.",
            "Synchronize the declared source documents with contract_id, policy_version, and policy_digest metadata.",
        ]
    elif status == "projection_drift":
        next_steps = [
            "Synchronize the declared source documents with the active policy contract before formal writes.",
        ]
    elif status == "needs_setup":
        next_steps = [
            "Repair OBSIDIAN_VAULT_PATH or start Claude Code from an existing Obsidian vault root.",
        ]
    else:
        next_steps = [
            "Repair the reported policy, Vault path, or reparse-point configuration before using formal workflows.",
        ]
    return {
        "status": status,
        "mode": "formal" if ready else "capture_only",
        "vault_count": len(roots),
        "formal_writes": "enabled" if ready else "blocked",
        "source_errors": errors,
        "warnings": warnings,
        "next_steps": next_steps,
        "read_only": True,
    }
