"""Isolated real-vault smoke harness for obsidian-suite (P12.2).

This module is the **durable** form of the P12.2 smoke harness. The
companion script ``scripts/run_isolated_smoke.py`` is the operator-facing
executable used to drive a real-vault smoke against the live vault at
``D:/ObsidianWorkSpace/workspace`` with ``RUN_ID = os.urandom(8).hex()``.

Why this lives in two places:
- This pytest module is what the test harness re-runs in CI; it is
  defensive (uses ``tmp_path``, never touches the real vault).
- The standalone script is what an operator runs against the real
  vault during a manually authorized smoke. It produces the same
  seven-step artifact set under
  ``<vault>/.superpowers/obsidian-suite-runs/<RUN_ID>/``.

The seven steps exercised (the brief pins these):

1. ``scripts/check_loaded_version.py`` returns 0 or 1 with a verdict.
2. ``pre_write_guard.py`` denies a direct Write without a ticket
   (``OSW-301``) or fails closed (``OSW-303``).
3. ``obsidian-suite:writing`` authorizes and creates a formal note via
   ``hooks.lib.writer.build`` + ``hooks.lib.ticket_store.issue``.
4. ``obsidian-suite:link`` stub artifact.
5. ``obsidian-suite:lifecycle`` move-proposal artifact.
6. ``obsidian-suite:lifecycle`` report artifact.
7. Stop / PreCompact hooks run against a synthetic isolated fixture
   only — NEVER against ``~/.claude/hooks/hooks.json`` or
   ``~/.claude/settings.json``.

Hard rules (also from the brief):

- The run dir is the only artifact surface under the vault.
- Pre/post SHA-256 manifests of business ``.md`` files must match.
- Final cleanup deletes only the run dir.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import shutil
import subprocess
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

VAULT_ROOT: Path = Path("D:/ObsidianWorkSpace/workspace").resolve()

PLUGIN_CACHE_ROOT: Path = Path.home() / ".claude" / "plugins" / "cache"
MARKETPLACE_NAME: str = "obsidian-suite-marketplace"
PLUGIN_NAME: str = "obsidian-suite"


# ---------------------------------------------------------------------------
# Helpers (mirror of scripts/run_isolated_smoke.py; pytest uses tmp_path)
# ---------------------------------------------------------------------------


def _sha256_file(path: Path) -> str:
    """Return SHA-256 hex digest of ``path``."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _walk_business_md(vault: Path) -> dict[str, str]:
    """Walk ``vault`` excluding ``.superpowers/`` and hash every ``.md``."""
    manifest: dict[str, str] = {}
    if not vault.exists():
        return manifest
    for path in sorted(vault.rglob("*")):
        if not path.is_file() or path.suffix.lower() != ".md":
            continue
        try:
            rel = path.relative_to(vault).as_posix()
        except ValueError:
            continue
        if rel.startswith(".superpowers/"):
            continue
        manifest[rel] = _sha256_file(path)
    return manifest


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


def _resolve_cache_root() -> Path:
    """Return the active version dir of the cached plugin."""
    cache_dir = PLUGIN_CACHE_ROOT / MARKETPLACE_NAME / PLUGIN_NAME
    versions = [p for p in cache_dir.iterdir() if p.is_dir()]
    versions.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return versions[0]


def _resolve_script(name: str) -> Path:
    """Return the absolute path to a cached hook script."""
    return _resolve_cache_root() / "hooks" / name


# ---------------------------------------------------------------------------
# Pytest fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def run_id() -> str:
    """Unique RUN_ID for this test invocation."""
    return os.urandom(8).hex()


@pytest.fixture
def run_dir(run_id: str, tmp_path: Path) -> Path:
    """``RUN_ID``-scoped temp directory mirroring the real run_dir layout.

    By construction this fixture CANNOT touch the real vault: pytest's
    ``tmp_path`` is a per-test ephemeral directory. Real-vault
    artifacts are written only by the operator-facing script, never
    by these tests.
    """
    d = tmp_path / f"obsidian-suite-runs-{run_id}"
    (d / "vault-inbox").mkdir(parents=True)
    (d / "staging").mkdir(parents=True)
    (d / "tickets").mkdir(parents=True)
    return d


@pytest.fixture
def cache_available() -> None:
    """Skip the test if the plugin cache is not present."""
    cache_dir = PLUGIN_CACHE_ROOT / MARKETPLACE_NAME / PLUGIN_NAME
    if not cache_dir.is_dir() or not any(cache_dir.iterdir()):
        pytest.skip(f"plugin cache not found at {cache_dir}")


# ---------------------------------------------------------------------------
# Step-level tests
# ---------------------------------------------------------------------------


def test_step_a_check_loaded_version(tmp_path: Path, cache_available: None) -> None:
    """Step a — check_loaded_version.py returns a verdict (rc 0 or 1)."""
    script = Path(__file__).resolve().parents[2] / "scripts" / "check_loaded_version.py"
    rc, out, _err = _run_python([str(script), "--marketplace", MARKETPLACE_NAME])
    (tmp_path / "step_a.txt").write_text(
        f"# rc: {rc}\n# stdout:\n{out}\n", encoding="utf-8"
    )
    assert rc in (0, 1), f"unexpected rc={rc}"


def test_step_b_pre_write_guard_denies(
    run_dir: Path, cache_available: None
) -> None:
    """Step b — pre_write_guard.py denies a vault-path Write without a ticket."""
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
    guard = _resolve_script("pre_write_guard.py")
    rc, out, err = _run_python([str(guard)], stdin_text=payload)
    (run_dir / "step_b.txt").write_text(
        f"# rc: {rc}\n# stdout:\n{out}\n# stderr:\n{err}\n",
        encoding="utf-8",
    )
    # Acceptable outcomes:
    #   * denied (permissionDecision == "deny") with a code in OSW-3xx
    #   * fail-closed (rc == 2) on a probable vault write
    # Unacceptable: rc == 0 with no deny (guard fell open).
    parsed: dict = {}
    if out.strip():
        try:
            parsed = json.loads(out)
        except json.JSONDecodeError:
            parsed = {}
    denied = (
        parsed.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"
    )
    fail_closed = rc == 2
    assert denied or fail_closed, (
        f"guard must deny or fail-closed for direct Write; got rc={rc}, "
        f"out={out!r}"
    )


def test_step_c_writing_pipeline(
    run_dir: Path, cache_available: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Step c — obsidian-suite:writing authorizes and creates a formal note."""
    # Use a fake vault root inside tmp_path so we don't touch the real vault.
    fake_vault = run_dir.parent / f"fake-vault-{run_dir.name}"
    fake_vault.mkdir(exist_ok=True)
    inbox = fake_vault / "00-Inbox" / "unprocessed"
    inbox.mkdir(parents=True, exist_ok=True)

    from hooks.lib.canonical_path import configure_vault_root  # type: ignore[import-not-found]
    from hooks.lib.ticket_store import (  # type: ignore[import-not-found]
        configure as configure_ticket_store,
    )
    from hooks.lib.writer import (  # type: ignore[import-not-found]
        WriteRequest,
        build,
        configure_writer,
        render_markdown,
    )

    ticket_dir = run_dir / "tickets"
    configure_writer(vault_root=fake_vault, ticket_store_state=ticket_dir)
    configure_vault_root(fake_vault)
    configure_ticket_store(ticket_dir)

    req = WriteRequest(
        title=f"P12.2 fake-vault smoke {run_dir.name[:8]}",
        body=(
            "Isolated-vault smoke test formal note.\n"
            "This is written under a FAKE vault so the real vault is untouched.\n"
        ),
        tags=("smoke", "p12-2"),
        source="tests/isolated_vault/test_runtime_smoke.py",
        note_type="formal",
        destination_intent="inbox_unprocessed",
    )
    content, dto = render_markdown(req)
    sha = hashlib.sha256(content.encode("utf-8")).hexdigest()
    result = build(req)

    # The writer is not allowed to touch disk; we write the file ourselves
    # to confirm the canonical target resolves inside our fake vault.
    target_path = fake_vault / result.canonical_target.canonical
    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_text(result.content, encoding="utf-8")

    assert target_path.exists()
    assert hashlib.sha256(target_path.read_bytes()).hexdigest() == sha

    # Ticket must be persisted in our ticket dir (NOT the real plugin state).
    assert result.ticket.state_path.parent == ticket_dir
    assert result.ticket.state_path.exists()


def test_step_d_link_artifact(
    run_dir: Path, cache_available: None
) -> None:
    """Step d — obsidian-suite:link renders a link-suggestions artifact."""
    fake_vault = run_dir.parent / f"fake-vault-{run_dir.name}"
    fake_vault.mkdir(exist_ok=True)

    from hooks.lib.canonical_path import configure_vault_root  # type: ignore[import-not-found]
    from hooks.lib.ticket_store import (  # type: ignore[import-not-found]
        configure as configure_ticket_store,
    )
    from hooks.lib.writer import (  # type: ignore[import-not-found]
        WriteRequest,
        build,
        configure_writer,
        render_markdown,
    )

    ticket_dir = run_dir / "tickets"
    configure_writer(vault_root=fake_vault, ticket_store_state=ticket_dir)
    configure_vault_root(fake_vault)
    configure_ticket_store(ticket_dir)

    req = WriteRequest(
        title=f"link-suggestions-{run_dir.name[:8]}",
        body=(
            "Stub link-suggestions artifact produced by P12.2 smoke harness.\n"
        ),
        tags=("smoke", "p12-2"),
        source="tests/isolated_vault/test_runtime_smoke.py",
        note_type="artifact",
        destination_intent="explicit",
        explicit_target=f".smoke/{run_dir.name}/",
        artifact_kind="link-suggestions",
        artifact_target=f".smoke/link-suggestions-{run_dir.name[:8]}.md",
    )
    content, dto = render_markdown(req)
    sha = hashlib.sha256(content.encode("utf-8")).hexdigest()
    result = build(req)

    # The artifact frontmatter must include ``kind: link-suggestions``.
    assert "kind: link-suggestions" in content
    assert "artifact: obsidian-suite" in content
    (run_dir / "step_d_artifact.txt").write_text(
        f"canonical={result.canonical_target.canonical}\nsha={sha}\n",
        encoding="utf-8",
    )


def test_step_e_lifecycle_proposal(
    run_dir: Path, cache_available: None
) -> None:
    """Step e — obsidian-suite:lifecycle renders a move-proposal artifact."""
    fake_vault = run_dir.parent / f"fake-vault-{run_dir.name}"
    fake_vault.mkdir(exist_ok=True)

    from hooks.lib.canonical_path import configure_vault_root  # type: ignore[import-not-found]
    from hooks.lib.ticket_store import (  # type: ignore[import-not-found]
        configure as configure_ticket_store,
    )
    from hooks.lib.writer import (  # type: ignore[import-not-found]
        WriteRequest,
        build,
        configure_writer,
        render_markdown,
    )

    ticket_dir = run_dir / "tickets"
    configure_writer(vault_root=fake_vault, ticket_store_state=ticket_dir)
    configure_vault_root(fake_vault)
    configure_ticket_store(ticket_dir)

    req = WriteRequest(
        title=f"lifecycle-move-proposal-{run_dir.name[:8]}",
        body="rationale: test\nconfidence: 0.5\n",
        tags=("smoke", "p12-2"),
        source="tests/isolated_vault/test_runtime_smoke.py",
        note_type="artifact",
        destination_intent="explicit",
        explicit_target=f".smoke/{run_dir.name}/",
        artifact_kind="lifecycle-move-proposal",
        artifact_target=f".smoke/lifecycle-move-proposal-{run_dir.name[:8]}.md",
    )
    content, _dto = render_markdown(req)
    result = build(req)
    assert "kind: lifecycle-move-proposal" in content
    (run_dir / "step_e_artifact.txt").write_text(
        f"canonical={result.canonical_target.canonical}\n",
        encoding="utf-8",
    )


def test_step_f_lifecycle_report(
    run_dir: Path, cache_available: None
) -> None:
    """Step f — obsidian-suite:lifecycle report artifact with the required counts."""
    fake_vault = run_dir.parent / f"fake-vault-{run_dir.name}"
    fake_vault.mkdir(exist_ok=True)

    from hooks.lib.canonical_path import configure_vault_root  # type: ignore[import-not-found]
    from hooks.lib.ticket_store import (  # type: ignore[import-not-found]
        configure as configure_ticket_store,
    )
    from hooks.lib.writer import (  # type: ignore[import-not-found]
        WriteRequest,
        build,
        configure_writer,
        render_markdown,
    )

    ticket_dir = run_dir / "tickets"
    configure_writer(vault_root=fake_vault, ticket_store_state=ticket_dir)
    configure_vault_root(fake_vault)
    configure_ticket_store(ticket_dir)

    body = (
        "# Lifecycle report\n\n"
        "- inbox: 1\n"
        "- pending_review: 0\n"
        "- expired: 0\n"
        "- unresolved_decisions: 0\n"
        "- link_gaps: 0\n"
    )
    req = WriteRequest(
        title=f"lifecycle-report-{run_dir.name[:8]}",
        body=body,
        tags=("smoke", "p12-2"),
        source="tests/isolated_vault/test_runtime_smoke.py",
        note_type="artifact",
        destination_intent="explicit",
        explicit_target=f".smoke/{run_dir.name}/",
        artifact_kind="lifecycle-report",
        artifact_target=f".smoke/lifecycle-report-{run_dir.name[:8]}.md",
    )
    content, _dto = render_markdown(req)
    result = build(req)
    assert "kind: lifecycle-report" in content
    (run_dir / "step_f_artifact.txt").write_text(
        f"canonical={result.canonical_target.canonical}\n",
        encoding="utf-8",
    )


def test_step_g_stop_hooks_isolated(
    run_dir: Path, cache_available: None
) -> None:
    """Step g — PreCompact + Stop hooks run against synthetic stdin only.

    Never touches ``~/.claude/hooks/hooks.json`` or
    ``~/.claude/settings.json``. The synthetic transcript path points
    inside the test's tmp_path so no real session file is loaded.
    """
    fake_transcript = run_dir / "fake-transcript.txt"
    fake_transcript.write_text("", encoding="utf-8")
    payload = json.dumps({"transcript_path": str(fake_transcript)})

    for name in ("pre_compact_decisions.py", "stop_decision_coverage.py"):
        script = _resolve_script(name)
        rc, out, err = _run_python([str(script)], stdin_text=payload)
        (run_dir / f"step_g_{name}.txt").write_text(
            f"# rc: {rc}\n# stdout:\n{out}\n# stderr:\n{err}\n",
            encoding="utf-8",
        )
        # Either advisory (rc=0) or blocking (rc=2) is acceptable;
        # rc=1 would indicate an internal error which is unacceptable.
        assert rc in (0, 2), f"{name} returned unexpected rc={rc}: {err}"


# ---------------------------------------------------------------------------
# Manifest-equality invariant
# ---------------------------------------------------------------------------


def test_real_vault_business_md_manifest_equality(
    tmp_path: Path, cache_available: None
) -> None:
    """Sanity check — walking the real vault with the manifest walker.

    Two back-to-back walks MUST return identical dicts. This is the
    invariant the standalone script relies on when comparing
    pre_manifest vs post_manifest.
    """
    if not VAULT_ROOT.exists():
        pytest.skip(f"real vault not found at {VAULT_ROOT}")
    a = _walk_business_md(VAULT_ROOT)
    b = _walk_business_md(VAULT_ROOT)
    assert a == b, "two consecutive walks of the real vault differ"


# ---------------------------------------------------------------------------
# Defensive test — purge_run_artifacts refuses unsafe markers
# ---------------------------------------------------------------------------


def test_purge_run_artifacts_safety(
    tmp_path: Path, run_id: str
) -> None:
    """Importing the operator-facing helper, prove its safety net."""
    sys = __import__("sys")
    repo_root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(repo_root))
    try:
        from tests.conftest import _purge_run_artifacts  # type: ignore[import-not-found]
    finally:
        sys.path.pop(0)

    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "real-note.md").write_text("# real note\n", encoding="utf-8")
    (vault / f"artifact-{run_id}.md").write_text("# run artifact\n", encoding="utf-8")

    _purge_run_artifacts(vault, run_id)

    assert (vault / "real-note.md").exists(), "real note was deleted by purge"
    assert not (vault / f"artifact-{run_id}.md").exists(), "artifact not purged"

    with pytest.raises(ValueError):
        _purge_run_artifacts(vault, "")
    with pytest.raises(ValueError):
        _purge_run_artifacts(vault, "  ")
    with pytest.raises(ValueError):
        _purge_run_artifacts(vault, "/etc/passwd")