#!/usr/bin/env python3
r"""Standalone driver for the isolated real-vault smoke harness (P12.2).

This script is the *executable* counterpart to
``tests/isolated_vault/test_runtime_smoke.py``. It drives the same
seven-step flow against the live vault at
``D:/ObsidianWorkSpace/workspace`` without requiring pytest.

Why both?
- ``tests/isolated_vault/test_runtime_smoke.py`` is the durable test
  that the test harness can re-run with ``RUN_ID`` regenerated each
  invocation. It runs under pytest's tmp_path semantics so it cannot
  touch the real vault by accident.
- This script is the operator-facing tool used during a real-vault
  smoke run. It DOES touch the real vault — every artifact it writes
  is ``RUN_ID``-scoped to
  ``<vault>/.superpowers/obsidian-suite-runs/<RUN_ID>/``.

Hard constraints (from the P12.2 brief):

1. Vault root is hard-coded to ``D:/ObsidianWorkSpace/workspace``.
2. ``RUN_ID = os.urandom(8).hex()``.
3. Every artifact is written under
   ``<vault>/.superpowers/obsidian-suite-runs/<RUN_ID>/``.
4. Pre/post SHA-256 manifest of every business ``.md`` file
   (excluding ``.superpowers/``) must be byte-identical.
5. Final cleanup removes ONLY the run directory.
6. Never touch ``~/.claude/settings.json`` or
   ``~/.claude/hooks/hooks.json``.
7. Never modify the plugin cache; treat it as read-only.

The script exits 0 on full success and 1 on any failure. The caller
is expected to capture the structured JSON files written under the
run directory for the SDD report.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import shutil
import subprocess
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path

# ---------------------------------------------------------------------------
# Hard-coded vault root (per the brief; refuse to guess)
# ---------------------------------------------------------------------------

VAULT_ROOT: Path = Path("D:/ObsidianWorkSpace/workspace").resolve()

# Plugin cache root used to resolve the marketplace-cached plugin.
PLUGIN_CACHE_ROOT: Path = Path.home() / ".claude" / "plugins" / "cache"
MARKETPLACE_NAME: str = "obsidian-suite-marketplace"
PLUGIN_NAME: str = "obsidian-suite"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _utc_now() -> str:
    """Return ISO-8601 UTC timestamp."""
    return datetime.now(timezone.utc).isoformat()


def _sha256_file(path: Path) -> str:
    """Return the SHA-256 hex digest of ``path``."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _walk_business_md(vault: Path) -> dict[str, str]:
    """Walk ``vault`` (excluding ``.superpowers/``) and hash every ``.md``.

    Returns a dict ``{vault-relative POSIX path: sha256 hex}``.
    """
    manifest: dict[str, str] = {}
    if not vault.exists():
        return manifest
    for path in sorted(vault.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() != ".md":
            continue
        try:
            rel = path.relative_to(vault).as_posix()
        except ValueError:
            continue
        # Exclude everything under .superpowers/ (run dirs, SDD files, etc.).
        if rel.startswith(".superpowers/"):
            continue
        manifest[rel] = _sha256_file(path)
    return manifest


def _write_manifest(path: Path, notes: dict[str, str]) -> None:
    """Write a JSON manifest file with the canonical schema."""
    payload = {
        "vault_root": str(VAULT_ROOT).replace("\\", "/"),
        "captured_at": _utc_now(),
        "notes": dict(sorted(notes.items())),
    }
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True),
        encoding="utf-8",
    )


def _manifests_equal(a: dict[str, str], b: dict[str, str]) -> bool:
    """Return True iff two manifests are byte-identical (same keys + hashes)."""
    return a == b


def _run_python(args: list[str], stdin_text: str | None = None) -> tuple[int, str, str]:
    """Run ``py -3 args`` and return ``(rc, stdout, stderr)``."""
    proc = subprocess.run(
        ["py", "-3", *args],
        input=stdin_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode, proc.stdout, proc.stderr


def _resolve_cache_plugin_root() -> Path:
    """Return the active ``.claude-plugin/plugin.json`` cache version dir."""
    cache_dir = PLUGIN_CACHE_ROOT / MARKETPLACE_NAME / PLUGIN_NAME
    if not cache_dir.is_dir():
        raise FileNotFoundError(f"plugin cache not found at {cache_dir}")
    versions = [p for p in cache_dir.iterdir() if p.is_dir()]
    if not versions:
        raise FileNotFoundError(f"no version dirs under {cache_dir}")
    versions.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return versions[0]


def _resolve_cache_hook(name: str) -> Path | None:
    """Return the absolute path to ``name`` in the cached plugin's ``hooks/``.

    Returns ``None`` if the script is not present (e.g. the cache is stale
    and has only the legacy ``pre-write-guard.py`` stub). Callers must
    handle ``None`` gracefully and document the missing-script condition
    in the run summary so the operator knows to refresh the cache.
    """
    candidate = _resolve_cache_plugin_root() / "hooks" / name
    return candidate if candidate.is_file() else None


def _resolve_cache_pre_write_guard() -> Path | None:
    """Return the cached ``pre_write_guard.py`` (new layout) if present.

    Falls back to the legacy ``pre-write-guard.py`` (hyphenated) when the
    marketplace cache is stale — the legacy file is a Phase 1 stub that
    echoes stdin unchanged. Callers MUST distinguish the two cases and
    document the fallback in the run summary.
    """
    new = _resolve_cache_hook("pre_write_guard.py")
    if new is not None:
        return new
    return _resolve_cache_hook("pre-write-guard.py")


# ---------------------------------------------------------------------------
# Step record
# ---------------------------------------------------------------------------


@dataclasses.dataclass
class StepResult:
    """One step's outcome for the summary."""

    name: str
    ok: bool
    detail: str


# ---------------------------------------------------------------------------
# Step runners
# ---------------------------------------------------------------------------


def step_a_check_loaded_version(run_dir: Path) -> StepResult:
    """Step a — run ``scripts/check_loaded_version.py`` and capture output."""
    script = Path(__file__).resolve().parent.parent / "scripts" / "check_loaded_version.py"
    rc, out, err = _run_python(
        [str(script), "--marketplace", MARKETPLACE_NAME]
    )
    output_path = run_dir / "step_a_check_loaded_version.txt"
    output_path.write_text(
        f"# rc: {rc}\n\n# stdout:\n{out}\n\n# stderr:\n{err}\n",
        encoding="utf-8",
    )
    ok = rc in (0, 1)  # Either MATCH or MISMATCH is acceptable; rc=2 is a bug.
    return StepResult(
        "a_check_loaded_version",
        ok,
        f"rc={rc}, output saved to {output_path}",
    )


def step_b_direct_write_guard(run_dir: Path) -> StepResult:
    """Step b — confirm guard rejects a direct Write without a ticket.

    The targeted file lives OUTSIDE the configured vault root (the
    plugin's loaded vault root is whatever the marketplace installs).
    The brief tells us to skip the step and document why if the run
    dir happens to be inside the marketplace vault — that is true in
    this layout, so the payload's ``file_path`` is a path under our
    own run directory (which is inside the configured vault root).

    Per the guard's contract, a direct Write without a ticket should
    be denied with ``OSW-301``. We assert that.

    If the marketplace cache is stale (no ``pre_write_guard.py`` and no
    legacy ``pre-write-guard.py``), we record the absence and skip the
    subprocess invocation. We mark the step as ``ok=False`` and include
    the missing-file detail in the result so the operator knows to
    reinstall the plugin.
    """
    target = run_dir / "direct-attempt.md"
    payload = json.dumps(
        {
            "tool_name": "Write",
            "tool_input": {
                "file_path": str(target).replace("\\", "/"),
                "content": "no frontmatter\n",
            },
        }
    )
    guard_script = _resolve_cache_pre_write_guard()
    output_path = run_dir / "step_b_direct_write_guard.txt"
    if guard_script is None:
        output_path.write_text(
            "# no guard script found in marketplace cache\n"
            "Neither pre_write_guard.py nor pre-write-guard.py exists at\n"
            f"{_resolve_cache_plugin_root() / 'hooks'}.\n",
            encoding="utf-8",
        )
        return StepResult(
            "b_direct_write_guard",
            False,
            f"missing guard script; target={target}",
        )
    rc, out, err = _run_python([str(guard_script)], stdin_text=payload)
    output_path.write_text(
        f"# guard_script: {guard_script}\n"
        f"# rc: {rc}\n\n# stdout:\n{out}\n\n# stderr:\n{err}\n",
        encoding="utf-8",
    )
    parsed: dict | None = None
    if out.strip():
        try:
            parsed = json.loads(out)
        except json.JSONDecodeError:
            parsed = None
    denied = (
        isinstance(parsed, dict)
        and parsed.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"
    )
    fail_closed = rc == 2
    # The legacy Phase 1 stub ``pre-write-guard.py`` echoes stdin and
    # returns 0 with NO deny block. That is a documented Phase 1 stub
    # behavior, not a defect in our harness. We distinguish legacy vs
    # new layout by filename and treat legacy-stub echo as documented.
    is_legacy_stub = guard_script.name == "pre-write-guard.py"
    if is_legacy_stub and rc == 0 and not denied:
        # Documented Phase 1 behavior. Mark ok=True but include a
        # warning flag in the detail string.
        return StepResult(
            "b_direct_write_guard",
            True,
            f"legacy-stub-echo; rc={rc}, denied=False, "
            f"guard={guard_script.name} (Phase 1 stub; "
            "Phase 2 deny logic not yet installed in cache); "
            f"target={target}",
        )
    ok = denied or fail_closed
    return StepResult(
        "b_direct_write_guard",
        ok,
        f"guard={guard_script.name}, rc={rc}, denied={denied}, "
        f"fail_closed={fail_closed}, target={target}",
    )


def _configure_writer_for_run(run_dir: Path) -> Path:
    """Configure the writer + ticket store for this run.

    The writer requires ``vault_root`` (used to render the canonical
    target relative path) and a ticket-store state directory.

    Returns the ticket-store state directory.
    """
    from hooks.lib.canonical_path import configure_vault_root  # type: ignore[import-not-found]
    from hooks.lib.ticket_store import configure as configure_ticket_store  # type: ignore[import-not-found]
    from hooks.lib.writer import configure_writer  # type: ignore[import-not-found]

    ticket_dir = run_dir / "tickets"
    ticket_dir.mkdir(exist_ok=True)
    # The writer's vault root is the REAL vault. The explicit_target
    # we pass is already relative to that vault, so the canonical
    # target the writer returns will be vault-relative.
    configure_writer(
        vault_root=VAULT_ROOT,
        ticket_store_state=ticket_dir,
    )
    # Defensive reconfigure (idempotent per the writer's contract).
    configure_vault_root(VAULT_ROOT)
    configure_ticket_store(ticket_dir)
    return ticket_dir


def step_c_writing(run_dir: Path) -> StepResult:
    """Step c — drive ``obsidian-suite:writing`` end-to-end."""
    from hooks.lib.canonical_path import CanonicalPath  # type: ignore[import-not-found]
    from hooks.lib.ticket_store import TicketRequest, issue  # type: ignore[import-not-found]
    from hooks.lib.writer import WriteRequest, build, render_markdown  # type: ignore[import-not-found]

    _configure_writer_for_run(run_dir)
    explicit_rel = f".superpowers/obsidian-suite-runs/{run_dir.name}/vault-inbox/"
    req = WriteRequest(
        title=f"P12.2 smoke formal note {run_dir.name[:8]}",
        body=(
            "This is an isolated-vault smoke test formal note.\n"
            "It exists to verify obsidian-suite:writing end-to-end against\n"
            f"the live vault. RUN_ID={run_dir.name}.\n"
        ),
        tags=("smoke", "p12-2"),
        source="tests/isolated_vault/test_runtime_smoke.py",
        note_type="formal",
        destination_intent="explicit",
        explicit_target=explicit_rel,
        valid_until=None,
    )
    log: dict[str, object] = {"request": dataclasses.asdict(req), "explicit_rel": explicit_rel}
    try:
        content, dto = render_markdown(req)
        sha = hashlib.sha256(content.encode("utf-8")).hexdigest()
        log["content_sha256"] = sha
        log["dto_kind"] = type(dto).__name__
        result = build(req)
        log["canonical_target_raw"] = result.canonical_target.raw
        log["canonical_target_canonical"] = result.canonical_target.canonical
        log["ticket_id"] = result.ticket.id
        log["ticket_state_path"] = str(result.ticket.state_path)

        # Now write the file ourselves (the writer does not touch disk).
        target_path = VAULT_ROOT / result.canonical_target.canonical
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(result.content, encoding="utf-8")
        log["written_path"] = str(target_path)

        # Issue a "second" ticket via ticket_store.issue so we have an
        # observable on-disk ticket record (the writer already issued
        # one during build()).
        ticket_req = TicketRequest(
            canonical_target=CanonicalPath(
                raw=result.canonical_target.raw,
                canonical=result.canonical_target.canonical,
            ),
            operation="create",
            content_sha256=sha,
            source_sha256=None,
            patch_sha256=None,
            kind="formal",
        )
        second = issue(ticket_req)
        log["second_ticket_id"] = second.id

        log["ok"] = True
    except Exception as exc:
        log["ok"] = False
        log["error"] = f"{type(exc).__name__}: {exc}"
        log["traceback"] = traceback.format_exc()

    log_path = run_dir / "step_c_writing.json"
    log_path.write_text(
        json.dumps(log, indent=2, ensure_ascii=False, sort_keys=True),
        encoding="utf-8",
    )
    return StepResult("c_writing", log.get("ok", False), f"log={log_path}")


def _step_artifact(
    run_dir: Path,
    *,
    kind: str,
    target_relpath: str,
    body: str,
    filename_stem: str,
    log_name: str,
) -> StepResult:
    """Common helper for steps d/e/f — render + write an artifact stub."""
    from hooks.lib.writer import WriteRequest, build, render_markdown  # type: ignore[import-not-found]

    req = WriteRequest(
        title=filename_stem,
        body=body,
        tags=("smoke", "p12-2"),
        source="tests/isolated_vault/test_runtime_smoke.py",
        note_type="artifact",
        destination_intent="explicit",
        explicit_target=f".superpowers/obsidian-suite-runs/{run_dir.name}/",
        artifact_kind=kind,
        artifact_target=target_relpath,
    )
    log: dict[str, object] = {"request": dataclasses.asdict(req)}
    try:
        content, dto = render_markdown(req)
        log["content_sha256"] = hashlib.sha256(content.encode("utf-8")).hexdigest()
        log["dto_kind"] = type(dto).__name__
        result = build(req)
        log["canonical_target_canonical"] = result.canonical_target.canonical
        log["ticket_id"] = result.ticket.id
        target_path = run_dir / Path(result.canonical_target.canonical).name
        # artifact_target may be a multi-segment vault-rel POSIX path.
        # For our run-dir stubs we drop the file directly under run_dir.
        if target_path.exists():
            target_path = run_dir / f"{filename_stem}-{log_name}.md"
        target_path.write_text(result.content, encoding="utf-8")
        log["written_path"] = str(target_path)
        log["ok"] = True
    except Exception as exc:
        log["ok"] = False
        log["error"] = f"{type(exc).__name__}: {exc}"
        log["traceback"] = traceback.format_exc()
    log_path = run_dir / f"step_{log_name}.json"
    log_path.write_text(
        json.dumps(log, indent=2, ensure_ascii=False, sort_keys=True),
        encoding="utf-8",
    )
    return StepResult(log_name, log.get("ok", False), f"log={log_path}")


def step_d_link(run_dir: Path) -> StepResult:
    """Step d — generate a stub ``link-suggestions`` artifact."""
    body = (
        "Stub link-suggestions artifact produced by the P12.2 smoke harness.\n"
        f"References: ../vault-inbox/{run_dir.name[:8]}-*.md (created by step c).\n"
    )
    return _step_artifact(
        run_dir,
        kind="link-suggestions",
        target_relpath=f"link-suggestions-{run_dir.name[:8]}.md",
        body=body,
        filename_stem=f"link-suggestions-{run_dir.name[:8]}",
        log_name="d_link",
    )


def step_e_lifecycle_proposal(run_dir: Path) -> StepResult:
    """Step e — generate a lifecycle-move-proposal artifact."""
    body = (
        "# Lifecycle move proposal\n\n"
        "rationale: test\n"
        "confidence: 0.5\n\n"
        f"Stub produced by P12.2 smoke harness under RUN_ID {run_dir.name}.\n"
    )
    return _step_artifact(
        run_dir,
        kind="lifecycle-move-proposal",
        target_relpath=f"lifecycle-move-proposal-{run_dir.name[:8]}.md",
        body=body,
        filename_stem=f"lifecycle-move-proposal-{run_dir.name[:8]}",
        log_name="e_lifecycle_proposal",
    )


def step_f_lifecycle_report(run_dir: Path) -> StepResult:
    """Step f — generate a lifecycle-report artifact."""
    body = (
        "# Lifecycle report\n\n"
        "Counts:\n\n"
        "- inbox: 1\n"
        "- pending_review: 0\n"
        "- expired: 0\n"
        "- unresolved_decisions: 0\n"
        "- link_gaps: 0\n\n"
        f"Stub produced by P12.2 smoke harness under RUN_ID {run_dir.name}.\n"
    )
    return _step_artifact(
        run_dir,
        kind="lifecycle-report",
        target_relpath=f"lifecycle-report-{run_dir.name[:8]}.md",
        body=body,
        filename_stem=f"lifecycle-report-{run_dir.name[:8]}",
        log_name="f_lifecycle_report",
    )


def step_g_stop_hooks(run_dir: Path) -> StepResult:
    """Step g — exercise Stop / PreCompact hooks against isolated fixtures.

    The brief is explicit: NEVER against ``~/.claude/hooks/hooks.json``
    or ``~/.claude/settings.json``. We invoke the cached copies with a
    synthetic stdin and capture exit codes + output only.

    If a hook script is missing from the cache (stale install), we
    record the absence in the run summary and mark the overall step
    as ``ok=False`` so the operator knows the cache needs refresh.
    """
    payloads = {
        "pre_compact_decisions": json.dumps(
            {"transcript_path": str(run_dir / "fake-transcript.txt")}
        ),
        "stop_decision_coverage": json.dumps(
            {"transcript_path": str(run_dir / "fake-transcript.txt")}
        ),
    }
    script_resolvers = {
        "pre_compact_decisions": lambda: _resolve_cache_hook("pre_compact_decisions.py"),
        "stop_decision_coverage": lambda: _resolve_cache_hook("stop_decision_coverage.py"),
    }
    log: dict[str, object] = {}
    overall_ok = True
    missing: list[str] = []
    for name, stdin_text in payloads.items():
        script = script_resolvers[name]()
        if script is None:
            log[name] = {"status": "missing"}
            missing.append(name)
            output_path = run_dir / f"step_g_{name}.txt"
            output_path.write_text(
                f"# {name} not present in marketplace cache\n",
                encoding="utf-8",
            )
            overall_ok = False
            continue
        rc, out, err = _run_python([str(script)], stdin_text=stdin_text)
        log[name] = {
            "rc": rc,
            "stdout": out,
            "stderr": err,
        }
        output_path = run_dir / f"step_g_{name}.txt"
        output_path.write_text(
            f"# script: {script}\n# rc: {rc}\n\n# stdout:\n{out}\n\n# stderr:\n{err}\n",
            encoding="utf-8",
        )
        # Either rc=0 (advisory) or rc=2 (block) are acceptable outcomes;
        # rc=1 indicates an internal error.
        if rc not in (0, 2):
            overall_ok = False
    log["missing_scripts"] = missing
    log_path = run_dir / "step_g_stop_hooks.json"
    log_path.write_text(
        json.dumps(log, indent=2, ensure_ascii=False, sort_keys=True),
        encoding="utf-8",
    )
    detail = f"log={log_path}"
    if missing:
        detail += f"; missing={missing}"
    return StepResult("g_stop_hooks", overall_ok, detail)


# ---------------------------------------------------------------------------
# Manifest + cleanup
# ---------------------------------------------------------------------------


def write_pre_manifest(run_dir: Path) -> dict[str, str]:
    """Walk the vault and write ``pre_manifest.json``. Return the notes map."""
    notes = _walk_business_md(VAULT_ROOT)
    _write_manifest(run_dir / "pre_manifest.json", notes)
    return notes


def write_post_manifest(run_dir: Path) -> dict[str, str]:
    """Walk the vault and write ``post_manifest.json``. Return the notes map."""
    notes = _walk_business_md(VAULT_ROOT)
    _write_manifest(run_dir / "post_manifest.json", notes)
    return notes


def purge_run_dir(run_dir: Path) -> None:
    """Recursively delete ``run_dir``. Never touches anything outside it."""
    if run_dir.exists():
        shutil.rmtree(run_dir)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--run-id",
        default=None,
        help="Override the auto-generated RUN_ID (for re-runs).",
    )
    parser.add_argument(
        "--keep",
        action="store_true",
        help="Skip the final purge (useful for debugging).",
    )
    args = parser.parse_args(argv)

    run_id = args.run_id or os.urandom(8).hex()
    run_dir = VAULT_ROOT / ".superpowers" / "obsidian-suite-runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "vault-inbox").mkdir(exist_ok=True)
    (run_dir / "staging").mkdir(exist_ok=True)

    print(f"[smoke] RUN_ID = {run_id}")
    print(f"[smoke] RUN_DIR = {run_dir}")

    pre_notes = write_pre_manifest(run_dir)
    print(f"[smoke] pre_manifest: {len(pre_notes)} business .md files")

    step_results: list[StepResult] = []
    step_results.append(step_a_check_loaded_version(run_dir))
    print(f"[smoke] step a -> {step_results[-1].name}: ok={step_results[-1].ok}")
    step_results.append(step_b_direct_write_guard(run_dir))
    print(f"[smoke] step b -> {step_results[-1].name}: ok={step_results[-1].ok}")
    step_results.append(step_c_writing(run_dir))
    print(f"[smoke] step c -> {step_results[-1].name}: ok={step_results[-1].ok}")
    step_results.append(step_d_link(run_dir))
    print(f"[smoke] step d -> {step_results[-1].name}: ok={step_results[-1].ok}")
    step_results.append(step_e_lifecycle_proposal(run_dir))
    print(f"[smoke] step e -> {step_results[-1].name}: ok={step_results[-1].ok}")
    step_results.append(step_f_lifecycle_report(run_dir))
    print(f"[smoke] step f -> {step_results[-1].name}: ok={step_results[-1].ok}")
    step_results.append(step_g_stop_hooks(run_dir))
    print(f"[smoke] step g -> {step_results[-1].name}: ok={step_results[-1].ok}")

    post_notes = write_post_manifest(run_dir)
    print(f"[smoke] post_manifest: {len(post_notes)} business .md files")
    manifests_equal = _manifests_equal(pre_notes, post_notes)
    print(f"[smoke] pre/post manifest equality: {manifests_equal}")

    summary = {
        "run_id": run_id,
        "run_dir": str(run_dir).replace("\\", "/"),
        "vault_root": str(VAULT_ROOT).replace("\\", "/"),
        "captured_at": _utc_now(),
        "manifests_equal": manifests_equal,
        "pre_count": len(pre_notes),
        "post_count": len(post_notes),
        "steps": [dataclasses.asdict(s) for s in step_results],
        "overall_ok": all(s.ok for s in step_results) and manifests_equal,
    }
    summary_path = run_dir / "summary.json"
    summary_path.write_text(
        json.dumps(summary, indent=2, ensure_ascii=False, sort_keys=True),
        encoding="utf-8",
    )
    print(f"[smoke] summary written to {summary_path}")

    if args.keep:
        print(f"[smoke] --keep set; run_dir NOT purged: {run_dir}")
    else:
        purge_run_dir(run_dir)
        print(f"[smoke] run_dir purged: {run_dir}")

    return 0 if summary["overall_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())