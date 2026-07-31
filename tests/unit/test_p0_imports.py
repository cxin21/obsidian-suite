"""P0.1 fix round 1/5 — regression tests for hooks package discoverability.

These tests pin the contract that after `pip install -e .[dev]`, the `hooks`
package (and future `hooks.lib`) is importable from any CWD. This blocks the
silent regression that P0.1 originally shipped (pyproject.toml `packages = []`).

Marked `@pytest.mark.unit` per the marker registry in pyproject.toml.
"""

from __future__ import annotations

import importlib
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]


def _hooks_spec():
    return importlib.util.find_spec("hooks")


@pytest.mark.unit
def test_hooks_installed_as_package() -> None:
    """`hooks` must be discoverable by setuptools (not just a CWD namespace).

    `pip install -e .[dev]` should register `hooks` as an importable package
    rooted at the repo's `hooks/` directory. Without that, `import hooks`
    only succeeds when the test runner's CWD happens to be the repo root.

    Acceptable proofs that setuptools registered the package:
    - regular package: `spec.origin` points to `hooks/__init__.py`
    - PEP 420 namespace: at least one `submodule_search_locations` entry
      is the `__editable__.<project>-<ver>.finder.__path_hook__` marker
      (the synthetic loader setuptools uses for editable-installed namespaces)
    """
    spec = _hooks_spec()
    assert spec is not None, "`hooks` not found on sys.path at all"
    locations = list(spec.submodule_search_locations or [])
    editable_marker = any("__editable__" in str(p) for p in locations)
    regular = spec.origin is not None and str(REPO_ROOT) in spec.origin
    assert editable_marker or regular, (
        f"`hooks` is not registered as an installed package "
        f"(origin={spec.origin!r}, submodule_search_locations={locations}). "
        "pyproject.toml must list `hooks` under "
        "[tool.setuptools.packages.find] so `pip install -e .[dev]` "
        "registers it."
    )


@pytest.mark.unit
def test_hooks_import_works_from_outside_repo(tmp_path: Path) -> None:
    """`import hooks` must succeed from a CWD that is NOT the repo root.

    The reviewer concern: P0.2 (and later) will run pytest from a CI checkout
    where the runner's CWD differs from the source tree. If `hooks` is only
    a CWD namespace (no setuptools registration), import from outside the
    repo fails with ModuleNotFoundError.
    """
    result = subprocess.run(
        [sys.executable, "-c", "import hooks; print(getattr(hooks, '__file__', 'namespace'))"],
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert result.returncode == 0, (
        f"`import hooks` failed from CWD={tmp_path}:\n"
        f"stdout={result.stdout}\nstderr={result.stderr}"
    )
    out = result.stdout.strip().splitlines()[-1] if result.stdout.strip() else ""
    assert out, f"no output from import probe: stdout={result.stdout!r} stderr={result.stderr!r}"


@pytest.mark.unit
def test_hooks_lib_subpackage_importable() -> None:
    """`hooks.lib` must be importable once P0.2 lands.

    Today (P0.1) `hooks/lib/` does not exist yet, so this fails with a clear
    ModuleNotFoundError. Once P0.2 ships the module + setuptools discovery,
    the same test will start to pass — proving the package discovery config
    covers `hooks.lib` too.
    """
    try:
        hooks_lib = importlib.import_module("hooks.lib")
    except ModuleNotFoundError as exc:
        pytest.fail(
            f"`hooks.lib` not importable: {exc}. "
            "pyproject.toml must include `hooks*` in [tool.setuptools.packages.find] "
            "so `pip install -e .[dev]` discovers the package."
        )
    assert hasattr(hooks_lib, "__path__"), (
        "`hooks.lib` imported but is not a package (missing __path__)."
    )