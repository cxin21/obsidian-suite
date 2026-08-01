#!/usr/bin/env python3
"""Static helper — print source vs cache ``plugin.json`` for obsidian-suite.

This script does **not** perform any vault operation. It is a
read-only sanity check used after every ``plugin.json`` version bump
during local development.

Usage::

    python scripts/check_loaded_version.py
    python scripts/check_loaded_version.py --marketplace obsidian-suite-local

Exit code:

* ``0`` — source and cache agree (MATCH), or no cache present and the
  operator has confirmed via ``--expect-cache-missing``.
* ``1`` — source and cache disagree (MISMATCH), or the cache exists
  but no version directory matches the source version.

The helper never writes to disk. It only reads two JSON files and
prints the comparison to stdout.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Layout this helper assumes. Override via --repo-root and --cache-root.
DEFAULT_REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CACHE_ROOT = Path.home() / ".claude" / "plugins" / "cache"
DEFAULT_MARKETPLACE = "obsidian-suite-local"
DEFAULT_PLUGIN = "obsidian-suite"

PLUGIN_JSON_REL = Path(".claude-plugin") / "plugin.json"


def _read_plugin_json(path: Path) -> dict[str, object] | None:
    """Return the JSON object at ``path`` or ``None`` if missing/invalid."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        print(f"[warn] could not read {path}: {exc}", file=sys.stderr)
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        print(f"[warn] {path} is not valid JSON: {exc}", file=sys.stderr)
        return None


def _summarise(label: str, payload: dict[str, object] | None) -> str:
    """Render ``label`` + ``version`` / ``description`` for printing."""
    if payload is None:
        return f"{label}: <missing>"
    version = payload.get("version", "<missing>")
    description = payload.get("description", "<missing>")
    return f"{label}:\n  version:     {version}\n  description: {description}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=DEFAULT_REPO_ROOT,
        help="Path to the plugin checkout (default: parent of scripts/).",
    )
    parser.add_argument(
        "--cache-root",
        type=Path,
        default=DEFAULT_CACHE_ROOT,
        help="Path to Claude Code plugin cache root.",
    )
    parser.add_argument(
        "--marketplace",
        default=DEFAULT_MARKETPLACE,
        help=(
            "Marketplace name as registered in ~/.claude/settings.json "
            "(default: obsidian-suite-local)."
        ),
    )
    parser.add_argument(
        "--plugin",
        default=DEFAULT_PLUGIN,
        help="Plugin name as written in marketplace.json (default: obsidian-suite).",
    )
    parser.add_argument(
        "--expect-cache-missing",
        action="store_true",
        help=(
            "Do not exit non-zero if the cache version directory is "
            "missing. Useful on first install before a clean restart."
        ),
    )
    args = parser.parse_args(argv)

    source_path = args.repo_root / PLUGIN_JSON_REL
    source_payload = _read_plugin_json(source_path)

    print(f"Source : {source_path}")
    print(_summarise("source", source_payload))

    if source_payload is None:
        print()
        print("VERDICT: SOURCE_MISSING")
        return 1

    cache_plugin_root = args.cache_root / args.marketplace / args.plugin
    print()
    print(f"Cache root: {cache_plugin_root}")

    if not cache_plugin_root.exists():
        print()
        print("VERDICT: CACHE_NOT_LOADED")
        if args.expect_cache_missing:
            return 0
        return 1

    # Multiple version directories may exist if the operator bumped
    # versions over time. We pick the most recently modified one and
    # compare against the source.
    version_dirs = [p for p in cache_plugin_root.iterdir() if p.is_dir()]
    if not version_dirs:
        print()
        print("VERDICT: CACHE_NOT_LOADED")
        return 1 if not args.expect_cache_missing else 0

    version_dirs.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    latest_cache_dir = version_dirs[0]
    cache_path = latest_cache_dir / PLUGIN_JSON_REL
    cache_payload = _read_plugin_json(cache_path)
    print()
    print(f"Latest cache dir: {latest_cache_dir}")
    print(_summarise("cache", cache_payload))

    if cache_payload is None:
        print()
        print("VERDICT: CACHE_INVALID")
        return 1

    source_version = source_payload.get("version")
    cache_version = cache_payload.get("version")
    source_description = source_payload.get("description")
    cache_description = cache_payload.get("description")

    print()
    if source_version == cache_version and source_description == cache_description:
        print("VERDICT: MATCH")
        return 0

    print("VERDICT: MISMATCH")
    print(
        "  diff(version):     "
        f"source={source_version!r} cache={cache_version!r}"
    )
    print(
        "  diff(description): "
        f"source={source_description!r} cache={cache_description!r}"
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())