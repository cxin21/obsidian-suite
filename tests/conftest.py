"""Shared pytest fixtures for the `obsidian-suite` test suite.

This file is the single source of truth for cross-test fixtures. Tests under
``tests/unit/``, ``tests/contract/``, ``tests/scenario/``, and
``tests/isolated_vault/`` all pick these up automatically (pytest discovery
walks from the test file up to the first ``conftest.py``).

Fixtures exposed (per ``task-P0.2-brief.md``):

- :func:`repo_root`           — absolute :class:`pathlib.Path` to the repo root.
- :func:`fixtures_dir`        — ``<repo_root>/tests/fixtures``.
- :func:`tmp_vault`           — fresh, isolated vault root; auto-cleanup via
  ``tmp_path`` at the end of each test.
- :func:`isolated_run_id`     — session-stable per test; format is
  ``<test_name>-<hex_salt>`` so run ids are debug-friendly while still unique.
- :func:`hook_stdin`          — indirect fixture that loads
  ``tests/fixtures/hook_input/<name>.json`` and returns the parsed dict.
- :func:`purge_run_artifacts` — returns the helper
  :func:`purge_run_artifacts` callable; see its docstring for the safety
  contract (refuses to operate outside ``vault``).

.. note::

    The ``hooks`` package is installed in editable mode (``pip install -e .[dev]``),
    so future tests can import from ``hooks.lib.*`` regardless of CWD.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Callable

import pytest


# ---------------------------------------------------------------------------
# Module-level constants
# ---------------------------------------------------------------------------

# ``tests/conftest.py`` lives at <repo_root>/tests/conftest.py, so its parent
# is the repo root. This is computed once at import time and reused by every
# fixture below (and exported so tests can dereference it directly).
REPO_ROOT: Path = Path(__file__).resolve().parents[1]
FIXTURES_DIR: Path = REPO_ROOT / "tests" / "fixtures"
HOOK_STDIN_DIR: Path = FIXTURES_DIR / "hook_input"


# ---------------------------------------------------------------------------
# Path fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session")
def repo_root() -> Path:
    """Absolute :class:`pathlib.Path` to the repo root.

    Session-scoped: the repo root is constant for the entire test run.
    """
    return REPO_ROOT


@pytest.fixture(scope="session")
def fixtures_dir() -> Path:
    """Path to ``<repo_root>/tests/fixtures``.

    Session-scoped: the fixture directory layout does not change during a
    test run.
    """
    return FIXTURES_DIR


# ---------------------------------------------------------------------------
# Vault + run-id fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def tmp_vault(tmp_path: Path) -> Path:
    """Fresh, isolated vault root created inside ``tmp_path``.

    The vault lives in pytest's managed ``tmp_path`` so it is automatically
    removed at the end of the test (``tmp_path`` cleanup is part of pytest's
    built-in ``tmp_path`` fixture). Tests therefore get a brand-new empty
    vault per invocation, with no shared state between tests.
    """
    vault = tmp_path / "vault"
    vault.mkdir()
    return vault


@pytest.fixture
def isolated_run_id(request: pytest.FixtureRequest) -> str:
    """Session-stable per-test run id, prefixed with the test node name.

    Format: ``<test_name>-<16-hex-char-salt>`` where the salt is generated
    fresh from ``os.urandom(8).hex()`` per fixture invocation. The test
    name prefix makes the id self-documenting in logs (``tmp/note-...``
    is much easier to debug than a bare hex blob), while the random salt
    ensures uniqueness across tests, even when the same test runs many
    times in a session.
    """
    salt = os.urandom(8).hex()
    return f"{request.node.name}-{salt}"


# ---------------------------------------------------------------------------
# Hook stdin fixture (indirect parametrize)
# ---------------------------------------------------------------------------


@pytest.fixture
def hook_stdin(request: pytest.FixtureRequest, fixtures_dir: Path) -> dict:
    """Load and parse ``tests/fixtures/hook_input/<request.param>.json``.

    Use ``indirect=True`` parametrize to pick the fixture name:

    .. code-block:: python

        @pytest.mark.parametrize("hook_stdin", ["sample"], indirect=True)
        def test_x(hook_stdin):
            assert hook_stdin["tool_name"] == "Write"
    """
    name: str = request.param
    path = fixtures_dir / "hook_input" / f"{name}.json"
    if not path.is_file():
        raise FileNotFoundError(
            f"hook_stdin fixture {name!r} not found at {path}. "
            "Add a JSON file under tests/fixtures/hook_input/."
        )
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# purge_run_artifacts
# ---------------------------------------------------------------------------


def _purge_run_artifacts(vault: Path, run_id: str) -> None:
    """Recursively delete files/dirs inside ``vault`` whose name contains ``run_id``.

    Safety contract (enforced):

    * Raises :class:`ValueError` if ``run_id`` is empty or whitespace-only
      — the empty string is a substring of every path name, so an empty
      marker would silently wipe the entire vault. An empty marker is not
      a marker.
    * Raises :class:`ValueError` if ``run_id`` is an absolute path
      (i.e. pointed outside the vault).
    * Raises :class:`ValueError` if ``run_id`` contains a ``..`` traversal
      segment.
    * Never escapes ``vault`` — paths resolved during the walk are all
      reached via :meth:`Path.rglob` rooted at the resolved vault, so the
      recursion stays inside the vault by construction.

    Files and directories whose names do NOT contain ``run_id`` are left
    untouched. Missing vault is a no-op (idempotent).
    """
    # Refuse empty / whitespace-only markers FIRST, before any other
    # check or filesystem traversal. ``""`` is a substring of every
    # path.name, so a purge with an empty marker would silently delete
    # the entire vault. An empty marker is not a marker.
    if not run_id or not run_id.strip():
        raise ValueError(
            f"run_id must be a non-empty, non-whitespace marker "
            f"(got {run_id!r}); an empty marker would match every "
            f"path in the vault and wipe it."
        )
    # Reject absolute paths (the marker is supposed to be a substring, not a path).
    if Path(run_id).is_absolute():
        raise ValueError(
            f"run_id must not be an absolute path (got {run_id!r}); "
            "pass a substring marker such as the run_id returned by "
            "the isolated_run_id fixture."
        )
    # Reject '..' traversal segments.
    if ".." in Path(run_id).parts:
        raise ValueError(
            f"run_id must not contain '..' traversal (got {run_id!r})."
        )

    vault_resolved = vault.resolve()
    if not vault_resolved.exists():
        # Idempotent: a missing vault is not an error.
        return

    # Snapshot the paths first so we don't mutate the iterator while deleting.
    for path in list(vault_resolved.rglob("*")):
        if run_id not in path.name:
            continue
        # rglob is rooted at vault_resolved, so every entry is inside the vault;
        # the safety check below is defence-in-depth against symlinks pointing
        # outside the vault.
        try:
            path.resolve().relative_to(vault_resolved)
        except ValueError as exc:
            raise ValueError(
                f"refusing to delete {path!r}: resolves outside vault {vault_resolved!r}"
            ) from exc
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path)


@pytest.fixture
def purge_run_artifacts() -> Callable[[Path, str], None]:
    """Return the :func:`purge_run_artifacts` helper.

    Wrapping the helper in a fixture keeps the safety contract explicit and
    lets tests inject it directly without exposing the module-level symbol:

    .. code-block:: python

        def test_purge(purge_run_artifacts, tmp_vault):
            purge_run_artifacts(tmp_vault, "some-run-id")
    """
    return _purge_run_artifacts
