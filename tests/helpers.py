import hashlib
import datetime
import json
import os
import re
import subprocess
import sys

PLUGIN_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
LIB_ROOT = os.path.join(PLUGIN_ROOT, "hooks", "lib")
if LIB_ROOT not in sys.path:
    sys.path.insert(0, LIB_ROOT)

import policy as governance_policy
import router as governance_router
import transaction
import validator


_is_reparse = transaction._is_reparse
_WIKILINK = re.compile(r"\[\[([^\]]+)\]\]")
_CACHE_DIRS = {
    "__pycache__",
    "cache",
    "cached-plugins",
    "node_modules",
    "plugin-cache",
    "plugin_cache",
}

def run_hook(script_name, payload, env_extra=None):
    env = dict(os.environ)
    env["CLAUDE_PLUGIN_ROOT"] = PLUGIN_ROOT
    if env_extra:
        env.update(env_extra)
    script = os.path.join(PLUGIN_ROOT, "hooks", script_name)
    r = subprocess.run(
        [sys.executable, script],
        input=json.dumps(payload, ensure_ascii=False),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**env, "PYTHONIOENCODING": "utf-8"},
    )
    return r

def decision(r):
    try:
        return json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"]
    except Exception:
        return "allow"


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _audit_root(root):
    canonical = transaction._canonical_root(os.path.abspath(root))
    if _is_reparse(canonical):
        raise ValueError("reparse_point:" + canonical)
    return canonical


def _relative_inside(root, path):
    absolute = os.path.abspath(path)
    try:
        inside = os.path.commonpath((root, absolute)) == root
    except ValueError:
        inside = False
    relative = os.path.relpath(absolute, root).replace("\\", "/")
    if not inside or relative == ".." or relative.startswith("../"):
        raise ValueError("path_traversal:" + absolute)
    return relative


def _skip_reason(name):
    lowered = name.lower()
    if name.startswith("."):
        return "hidden_runtime"
    if lowered in _CACHE_DIRS or lowered.endswith("-cache"):
        return "plugin_cache"
    return None


def _audit_files(root, skip_runtime=True):
    files = []
    skipped = []
    pending = [root]
    while pending:
        directory = pending.pop()
        if _is_reparse(directory):
            if directory == root:
                raise ValueError("reparse_point:" + directory)
            skipped.append(
                {
                    "path": _relative_inside(root, directory),
                    "reason": "reparse_point",
                }
            )
            continue
        transaction._reject_reparse_chain(root, directory)
        with os.scandir(directory) as entries:
            for entry in sorted(entries, key=lambda item: item.name.casefold()):
                path = entry.path
                relative = _relative_inside(root, path)
                if _is_reparse(path):
                    skipped.append({"path": relative, "reason": "reparse_point"})
                    continue
                reason = _skip_reason(entry.name) if skip_runtime else None
                if reason:
                    skipped.append({"path": relative, "reason": reason})
                    continue
                if entry.is_dir(follow_symlinks=False):
                    pending.append(path)
                elif entry.is_file(follow_symlinks=False):
                    files.append(path)
    return sorted(files, key=lambda path: _relative_inside(root, path).casefold()), sorted(
        skipped, key=lambda item: (item["path"].casefold(), item["reason"])
    )


def snapshot_tree(root):
    """Hash every regular vault file, including runtime/cache, without following links."""
    canonical = _audit_root(root)
    files, _ = _audit_files(canonical, skip_runtime=False)
    return {
        _relative_inside(canonical, path): file_sha256(path)
        for path in files
    }


def governed_note(**overrides) -> str:
    fields = {
        "okm": "timeless",
        "title": "Example Note",
        "created": "2026-08-04",
        "tags": "[one, two, three]",
        "status": "active",
        "kind": "knowledge",
    }
    fields.update(overrides)
    frontmatter = "\n".join(f"{key}: {value}" for key, value in fields.items())
    return "---\n" + frontmatter + "\n---\n# Example\n"


def recall_read_only(root, query, limit=8):
    """Run bounded recall and prove the vault tree is unchanged."""
    import recall

    before = snapshot_tree(root)
    first = recall.recall(root, query, limit=limit)
    second = recall.recall(root, query, limit=limit)
    after = snapshot_tree(root)
    return {
        "packet": first,
        "repeat_packet": second,
        "before": before,
        "after": after,
        "unchanged": before == after,
        "deterministic": first == second,
    }


def _normalized_link(value):
    target = value.split("|", 1)[0].split("#", 1)[0].strip().replace("\\", "/")
    if target.lower().endswith(".md"):
        target = target[:-3]
    return target.strip("/")


def _policy_source_drift(root, contract):
    reparse_errors = []
    for source in contract.get("source_documents", []):
        normalized = str(source).replace("\\", "/")
        if os.path.isabs(normalized) or ".." in normalized.split("/"):
            continue
        absolute = os.path.abspath(os.path.join(root, *normalized.split("/")))
        try:
            transaction._reject_reparse_chain(root, absolute)
        except ValueError as exc:
            reparse_errors.append("source_document_" + str(exc))
    if reparse_errors:
        return sorted(reparse_errors)
    return governance_policy.check_source_sync(root, contract)


def _manifest_move_sources(root, contract, accepted_manifest):
    if accepted_manifest is None:
        return []
    if not isinstance(accepted_manifest, dict):
        raise ValueError("invalid_manifest")
    expected_digest = governance_policy.policy_digest(contract)
    if (
        accepted_manifest.get("preflight", {}).get("policy_version")
        != contract["policy_version"]
        or accepted_manifest.get("policy_digest") != expected_digest
    ):
        raise ValueError("manifest_policy_mismatch")
    transaction._preflight_apply(root, accepted_manifest)
    return sorted(
        operation["source"]
        for operation in accepted_manifest["operations"]
        if operation["type"] == "move"
    )


def audit_vault(root, contract, accepted_manifest=None):
    """Return a deterministic read-only vault audit; never apply a manifest."""
    canonical = _audit_root(root)
    files, skipped = _audit_files(canonical)
    notes = {}
    unreadable = []
    for path in files:
        if not path.lower().endswith(".md"):
            continue
        relative = _relative_inside(canonical, path)
        try:
            with open(path, encoding="utf-8") as handle:
                notes[relative] = handle.read()
        except (OSError, UnicodeDecodeError):
            unreadable.append(
                {"path": relative, "errors": ["unreadable_markdown"]}
            )

    routing_status = {"route": 0, "pending_review": 0, "exempt": 0}
    route_results = {}
    hard_failures = list(unreadable)
    lifecycle_advisories = {}
    stale = []
    for relative in sorted(notes, key=str.casefold):
        content = notes[relative]
        route = governance_router.route_note(relative, content, contract)
        route_results[relative] = route
        routing_status[route["status"]] = routing_status.get(route["status"], 0) + 1
        validation = validator.validate_note(
            relative, content, contract, as_of=datetime.date.today().isoformat()
        )
        errors = list(validation["hard_errors"])
        advisories = list((validation.get("lifecycle") or {}).get("advisories") or [])
        if advisories:
            lifecycle_advisories[relative] = sorted(set(advisories))
        if errors:
            hard_failures.append({"path": relative, "errors": errors})
        if "stale_dated_note" in (validation.get("lifecycle") or {}).get("advisories", []):
            stale.append(relative)

    routed = [result for result in route_results.values() if result["status"] == "route"]
    known_owners = sum(result["owner"] != "unknown" for result in routed)
    owner_coverage = {
        "known": known_owners,
        "unknown": len(routed) - known_owners,
        "coverage": known_owners / len(routed) if routed else 1.0,
    }

    identity = {}
    for relative in notes:
        without_extension = relative[:-3]
        identity.setdefault(without_extension.casefold(), set()).add(relative)
        identity.setdefault(os.path.basename(without_extension).casefold(), set()).add(relative)
    outgoing = {relative: set() for relative in notes}
    incoming = {relative: 0 for relative in notes}
    unresolved = []
    for relative, content in notes.items():
        for raw_target in _WIKILINK.findall(content):
            target = _normalized_link(raw_target)
            matches = identity.get(target.casefold(), set()) if target else set()
            if len(matches) != 1:
                unresolved.append({"source": relative, "target": target})
                continue
            resolved = next(iter(matches))
            outgoing[relative].add(resolved)
            incoming[resolved] += 1
    orphan_notes = sorted(
        relative
        for relative in notes
        if route_results[relative]["status"] != "exempt"
        and not outgoing[relative]
        and incoming[relative] == 0
    )

    safety_failures = []
    if "delete" in transaction.SUPPORTED_OPERATIONS:
        safety_failures.append("delete_operation_supported")

    return {
        "files_scanned": len(notes) + len(unreadable),
        "routing_status": routing_status,
        "owner_coverage": owner_coverage,
        "hard_validation_failures": sorted(
            hard_failures, key=lambda item: item["path"].casefold()
        ),
        "lifecycle_advisories": {
            path: lifecycle_advisories[path]
            for path in sorted(lifecycle_advisories, key=str.casefold)
        },
        "pending_review_count": routing_status.get("pending_review", 0),
        "stale_dated_notes": sorted(stale),
        "orphan_notes": orphan_notes,
        "unresolved_wikilinks": sorted(
            unresolved,
            key=lambda item: (item["source"].casefold(), item["target"].casefold()),
        ),
        "policy_source_drift": _policy_source_drift(canonical, contract),
        "would_move_files": _manifest_move_sources(
            canonical, contract, accepted_manifest
        ),
        "skipped": skipped,
        "hard_safety_invariant_failures": safety_failures,
    }
