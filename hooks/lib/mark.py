#!/usr/bin/env python3
"""CLI for capability-scoped and legacy marker operations."""

import argparse
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import state
import transaction
import vault_context


def _parser():
    parser = argparse.ArgumentParser(prog="mark.py")
    subparsers = parser.add_subparsers(dest="command")
    drop = subparsers.add_parser("drop")
    drop.add_argument("--capability", choices=sorted(state.CAPABILITIES))
    drop.add_argument("--manifest")
    drop.add_argument("--target", action="append", default=[])
    accept = subparsers.add_parser("accept")
    accept.add_argument("--capability", choices=sorted(state.MANIFEST_CAPABILITIES), required=True)
    accept.add_argument("--manifest-file", required=True)
    apply_cmd = subparsers.add_parser("apply")
    apply_cmd.add_argument("--manifest-file", required=True)
    apply_cmd.add_argument("--backup-root", required=False)
    apply_cmd.add_argument("--output", required=False)
    verify_cmd = subparsers.add_parser("verify")
    verify_cmd.add_argument("--manifest-file", required=True)
    rollback_cmd = subparsers.add_parser("rollback")
    rollback_cmd.add_argument("--backup-root", required=True)
    rollback_cmd.add_argument("--manifest", required=False)
    subparsers.add_parser("status")
    return parser


def _default_backup_root(root, manifest_id):
    parent = os.path.dirname(root)
    name = os.path.basename(root)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    candidate = os.path.join(parent, name + "-backup-" + manifest_id[:8] + "-" + stamp)
    suffix = 0
    while os.path.lexists(candidate):
        suffix += 1
        candidate = os.path.join(
            parent,
            name + "-backup-" + manifest_id[:8] + "-" + stamp + "-" + str(suffix),
        )
    return candidate



def _resolve_vault_root(normcased_root):
    """Resolve the actual vault root path from a normcased manifest preflight root."""
    for candidate in vault_context.configured_vault_roots():
        if os.path.normcase(candidate) == os.path.normcase(normcased_root):
            return candidate
    return normcased_root

def _cmd_apply(args):
    with open(args.manifest_file, encoding="utf-8") as handle:
        manifest = json.load(handle)
    manifest_id = manifest.get("manifest_id")
    if not isinstance(manifest_id, str):
        raise ValueError("invalid_manifest: missing manifest_id")
    record = state.find_dropped_manifest_capability(manifest_id)
    if record is None:
        raise ValueError("capability_not_dropped:" + manifest_id)
    root = manifest.get("preflight", {}).get("root")
    if not isinstance(root, str) or not root.strip():
        raise ValueError("invalid_manifest_root")
    root = _resolve_vault_root(root)
    backup_root = args.backup_root or _default_backup_root(root, manifest_id)
    applied = transaction.apply_manifest(root, manifest, backup_root)
    try:
        transaction.complete_transaction(root, manifest_id)
    except (OSError, ValueError):
        pass
    state.consume_manifest_capability(manifest_id)
    output_path = args.output or os.path.splitext(args.manifest_file)[0] + ".applied.json"
    with open(output_path, "w", encoding="utf-8") as handle:
        json.dump(applied, handle, ensure_ascii=False, indent=2, sort_keys=True)
    print("[obsidian-suite] manifest applied: " + manifest_id)
    print("[obsidian-suite] backup: " + applied["backup_root"])
    print("[obsidian-suite] output: " + output_path)
    return 0


def _cmd_verify(args):
    with open(args.manifest_file, encoding="utf-8") as handle:
        applied = json.load(handle)
    root = applied.get("preflight", {}).get("root")
    if not isinstance(root, str) or not root.strip():
        raise ValueError("invalid_manifest_root")
    result = transaction.verify_manifest(root, applied)
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if result.get("ok") else 1


def _cmd_rollback(args):
    backup_root = os.path.abspath(args.backup_root)
    manifest_path = os.path.join(backup_root, "manifest.json")
    with open(manifest_path, encoding="utf-8") as handle:
        proposal = json.load(handle)
    root = proposal.get("preflight", {}).get("root")
    if not isinstance(root, str) or not root.strip():
        raise ValueError("invalid_backup_manifest_root")
    root = _resolve_vault_root(root)
    result = transaction.rollback_manifest(root, backup_root)
    original_id = result.get("manifest_id") or proposal.get("manifest_id", "")
    rollback_manifest_id = getattr(args, "manifest", None)
    if rollback_manifest_id:
        record = state.find_dropped_manifest_capability(rollback_manifest_id)
        if record is not None and record.get("capability") == "rollback":
            state.consume_manifest_capability(rollback_manifest_id)
    else:
        value = state.load_state()
        rollback_records = [
            r for r in value.get("capabilities", [])
            if isinstance(r, dict) and r.get("capability") == "rollback"
        ]
        if len(rollback_records) == 1:
            state.consume_manifest_capability(rollback_records[0]["manifest_id"])
    print("[obsidian-suite] rollback complete: " + str(original_id))
    return 0


def main():
    args = _parser().parse_args()
    if args.command == "accept":
        try:
            with open(args.manifest_file, encoding="utf-8") as handle:
                manifest = json.load(handle)
            accepted = state.accept_manifest(manifest, args.capability)
            print("[obsidian-suite] manifest accepted: " + accepted["manifest_id"])
            return 0
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            print("[obsidian-suite] manifest acceptance FAILED: " + str(exc), file=sys.stderr)
            return 1
    if args.command in {None, "drop"}:
        try:
            if args.command is None or args.capability is None:
                ok = state.drop_skill_marker()
                print(
                    "[obsidian-suite] legacy capture marker dropped"
                    if ok
                    else "[obsidian-suite] marker drop FAILED"
                )
                return 0 if ok else 1
            record = state.drop_capability(args.capability, args.manifest, args.target)
            print("[obsidian-suite] capability dropped: " + record["capability"])
            return 0
        except (OSError, ValueError) as exc:
            print("[obsidian-suite] capability drop FAILED: " + str(exc), file=sys.stderr)
            return 1
    if args.command == "apply":
        try:
            return _cmd_apply(args)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            print("[obsidian-suite] apply FAILED: " + str(exc), file=sys.stderr)
            return 1
    if args.command == "verify":
        try:
            return _cmd_verify(args)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            print("[obsidian-suite] verify FAILED: " + str(exc), file=sys.stderr)
            return 1
    if args.command == "rollback":
        try:
            return _cmd_rollback(args)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            print("[obsidian-suite] rollback FAILED: " + str(exc), file=sys.stderr)
            return 1
    if args.command == "status":
        value = state.load_state()
        capabilities = [
            item.get("capability")
            for item in value.get("capabilities", [])
            if isinstance(item, dict)
        ]
        if capabilities:
            print("[obsidian-suite] capabilities: " + ",".join(capabilities))
        else:
            valid = state.has_valid_skill_marker()
            print("[obsidian-suite] marker valid: " + ("yes" if valid else "no"))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
