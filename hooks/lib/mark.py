#!/usr/bin/env python3
"""CLI for capability-scoped and legacy marker operations."""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import state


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
    subparsers.add_parser("status")
    return parser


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
