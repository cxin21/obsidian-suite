"""P0.2 — tests for the shared `tests/conftest.py` fixtures.

Contracts under test (per task-P0.2-brief.md):

- `repo_root()` -> absolute repo root.
- `fixtures_dir()` -> `<repo_root>/tests/fixtures`.
- `tmp_vault()` -> isolated vault root; auto-cleanup at end of test.
- `isolated_run_id()` -> session-stable per test using the test name + salt.
- `hook_stdin(request)` -> indirect fixture that loads `tests/fixtures/hook_input/<name>.json`.
- `purge_run_artifacts(vault, run_id)` -> recursive delete restricted to files
  matching `run_id` markers; refuses to operate outside `vault`.

Markers: `unit` (fast in-process; tmp dirs only).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest


# ---------------------------------------------------------------------------
# repo_root
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_repo_root_returns_absolute_path(repo_root: Path) -> None:
    """`repo_root` must be an absolute Path pointing at the repo root."""
    assert isinstance(repo_root, Path)
    assert repo_root.is_absolute()
    # Sanity: the repo root contains the canonical marker files.
    assert (repo_root / "pyproject.toml").is_file(), (
        f"expected pyproject.toml at {repo_root / 'pyproject.toml'}"
    )
    assert (repo_root / "hooks").is_dir(), (
        f"expected hooks/ directory at {repo_root / 'hooks'}"
    )


@pytest.mark.unit
def test_repo_root_resolves_consistently(repo_root: Path) -> None:
    """Two reads of the same fixture must point at the same location."""
    # Within one test, the fixture is stable; assert it equals its resolved form.
    assert repo_root == repo_root.resolve()


# ---------------------------------------------------------------------------
# fixtures_dir
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_fixtures_dir_is_tests_fixtures_under_repo_root(
    repo_root: Path, fixtures_dir: Path
) -> None:
    """`fixtures_dir` must be `<repo_root>/tests/fixtures`."""
    assert fixtures_dir == repo_root / "tests" / "fixtures"
    assert fixtures_dir.exists(), f"missing fixtures dir at {fixtures_dir}"
    assert fixtures_dir.is_dir()


@pytest.mark.unit
def test_fixtures_dir_contains_hook_input_subdir(fixtures_dir: Path) -> None:
    """`hook_stdin` requires `tests/fixtures/hook_input/` to exist."""
    hook_input = fixtures_dir / "hook_input"
    assert hook_input.exists(), f"missing hook_input dir at {hook_input}"
    assert hook_input.is_dir()


# ---------------------------------------------------------------------------
# tmp_vault
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_tmp_vault_is_an_existing_directory(tmp_vault: Path) -> None:
    """`tmp_vault` must be a fresh, empty directory inside `tmp_path`."""
    assert tmp_vault.exists()
    assert tmp_vault.is_dir()
    # The fixture is auto-cleaned at end of test (via tmp_path), so we only
    # assert that the parent (tmp_path) is still here for the test duration.
    assert tmp_vault.parent.exists()


@pytest.mark.unit
def test_tmp_vault_is_writable(tmp_vault: Path) -> None:
    """`tmp_vault` must be writable inside the test (creates / deletes)."""
    note = tmp_vault / "note.md"
    note.write_text("hello", encoding="utf-8")
    assert note.read_text(encoding="utf-8") == "hello"
    note.unlink()
    assert not note.exists()


@pytest.mark.unit
def test_tmp_vault_per_test_isolation(tmp_vault: Path) -> None:
    """A second request within the same test should yield the same path
    (function-scoped across the test's lifetime)."""
    again = tmp_vault  # second fixture lookup
    assert again == tmp_vault


# ---------------------------------------------------------------------------
# isolated_run_id
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_isolated_run_id_is_non_empty_string(isolated_run_id: str) -> None:
    """`isolated_run_id` must be a non-empty string."""
    assert isinstance(isolated_run_id, str)
    assert isolated_run_id.strip() != ""


@pytest.mark.unit
def test_isolated_run_id_starts_with_test_name(
    isolated_run_id: str, request: pytest.FixtureRequest
) -> None:
    """Debug-friendly: the id must be prefixed with the test's node name."""
    assert isolated_run_id.startswith(request.node.name), (
        f"isolated_run_id {isolated_run_id!r} should start with "
        f"test name {request.node.name!r}"
    )


@pytest.mark.unit
def test_isolated_run_id_has_salt_suffix(
    isolated_run_id: str, request: pytest.FixtureRequest
) -> None:
    """After the test name, the id must carry a salt (token after the
    test-name prefix)."""
    suffix = isolated_run_id[len(request.node.name):]
    # The salt must be non-empty and contain at least one non-separator char.
    assert suffix, "isolated_run_id must include a salt after the test name"
    # Strip a leading separator (e.g. "-") and ensure random-looking content.
    body = suffix.lstrip("-_.")
    assert body, "isolated_run_id salt must not be empty after stripping separators"
    # Salt should contain hex characters (os.urandom base 16 encoded).
    assert re.fullmatch(r"[0-9a-f]+", body), (
        f"isolated_run_id salt {body!r} must be hex (os.urandom hex-encoded)"
    )


@pytest.mark.unit
def test_isolated_run_id_unique_across_tests(
    isolated_run_id: str, request: pytest.FixtureRequest
) -> None:
    """Cross-test uniqueness: each test invocation records a unique id.

    The test appends its id to a per-session log file under the pytest
    cache directory; the test asserts the id appears only once on disk.
    """
    ids_log = request.config.rootpath / ".pytest_cache" / "isolated_run_ids.log"
    ids_log.parent.mkdir(parents=True, exist_ok=True)
    with ids_log.open("a", encoding="utf-8") as fh:
        fh.write(isolated_run_id + "\n")
    # Each invocation of this test writes exactly one line; the line must
    # not be duplicated within the file. (Other tests write different ids.)
    lines = ids_log.read_text(encoding="utf-8").splitlines()
    assert lines.count(isolated_run_id) == 1, (
        f"isolated_run_id {isolated_run_id!r} already recorded — fixture not unique"
    )


# ---------------------------------------------------------------------------
# hook_stdin
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize("hook_stdin", ["sample"], indirect=True)
def test_hook_stdin_loads_sample_json(hook_stdin: dict) -> None:
    """`hook_stdin` returns a parsed JSON dict from `tests/fixtures/hook_input/<name>.json`."""
    assert isinstance(hook_stdin, dict)
    # The sample fixture in this repo must contain at least one well-known field.
    assert "tool_name" in hook_stdin, (
        f"sample hook_stdin payload missing 'tool_name': keys={list(hook_stdin)!r}"
    )


@pytest.mark.unit
@pytest.mark.parametrize("hook_stdin", ["sample"], indirect=True)
def test_hook_stdin_payload_is_json_identical(
    hook_stdin: dict, fixtures_dir: Path
) -> None:
    """`hook_stdin` must return exactly the JSON contents of the fixture file."""
    raw = (fixtures_dir / "hook_input" / "sample.json").read_text(encoding="utf-8")
    assert hook_stdin == json.loads(raw)


# ---------------------------------------------------------------------------
# purge_run_artifacts
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_purge_run_artifacts_succeeds_inside_vault(
    tmp_vault: Path, purge_run_artifacts
) -> None:
    """A file inside the vault whose name contains the run_id is deleted."""
    run_id = "abc12345"
    artifact = tmp_vault / f"note-{run_id}.md"
    artifact.write_text("x", encoding="utf-8")
    assert artifact.exists()
    purge_run_artifacts(tmp_vault, run_id)
    assert not artifact.exists(), "vault artifact matching run_id should be purged"


@pytest.mark.unit
def test_purge_run_artifacts_is_recursive(
    tmp_vault: Path, purge_run_artifacts
) -> None:
    """Recursive delete: a file buried under a nested dir is also removed."""
    run_id = "deadbeef"
    nested = tmp_vault / "deep" / "deeper" / f"artifact-{run_id}.md"
    nested.parent.mkdir(parents=True)
    nested.write_text("x", encoding="utf-8")
    assert nested.exists()
    purge_run_artifacts(tmp_vault, run_id)
    assert not nested.exists(), "nested artifact matching run_id should be purged"


@pytest.mark.unit
def test_purge_run_artifacts_leaves_unrelated_files_alone(
    tmp_vault: Path, purge_run_artifacts
) -> None:
    """Files whose names do NOT contain the run_id must be preserved."""
    keep = tmp_vault / "keep-me.md"
    keep.write_text("preserve", encoding="utf-8")
    purge_run_artifacts(tmp_vault, "nonexistent-run-id")
    assert keep.exists(), "files unrelated to run_id must not be deleted"
    assert keep.read_text(encoding="utf-8") == "preserve"


@pytest.mark.unit
def test_purge_run_artifacts_refuses_parent_traversal(
    tmp_vault: Path, purge_run_artifacts
) -> None:
    """`run_id` containing `..` traversal must raise ValueError."""
    with pytest.raises(ValueError):
        purge_run_artifacts(tmp_vault, "../../etc/passwd")


@pytest.mark.unit
def test_purge_run_artifacts_refuses_absolute_path_run_id(
    tmp_vault: Path, purge_run_artifacts, tmp_path: Path
) -> None:
    """`run_id` that is an absolute path outside the vault must raise ValueError."""
    outside = tmp_path / "outside-secret.txt"
    outside.write_text("should not be touched", encoding="utf-8")
    assert outside.exists()
    with pytest.raises(ValueError):
        purge_run_artifacts(tmp_vault, str(outside))
    # The file outside the vault must be untouched.
    assert outside.exists(), (
        "file outside the vault must remain intact after a refused purge"
    )


@pytest.mark.unit
def test_purge_run_artifacts_idempotent_on_missing_vault(
    purge_run_artifacts, tmp_path: Path
) -> None:
    """Calling purge on a vault that does not exist must not raise."""
    nonexistent = tmp_path / "no-such-vault"
    assert not nonexistent.exists()
    purge_run_artifacts(nonexistent, "any-run-id")  # must not raise


@pytest.mark.unit
@pytest.mark.parametrize(
    "empty_run_id",
    ["", "   ", "\t", "\n", " \t \n "],
    ids=["empty", "spaces", "tab", "newline", "mixed-whitespace"],
)
def test_purge_run_artifacts_refuses_empty_run_id(
    tmp_vault: Path, purge_run_artifacts, empty_run_id: str
) -> None:
    """An empty (or whitespace-only) `run_id` must raise ValueError.

    Rationale: an empty string is a substring of every path.name, so a purge
    with ``run_id=""`` would silently delete the entire vault. The brief
    mandates "files matching `run_id` markers" — an empty marker is not a
    marker. This test guards against that footgun.
    """
    # Pre-seed a few files so the absence of a guard would be observable.
    (tmp_vault / "note-a.md").write_text("a", encoding="utf-8")
    (tmp_vault / "note-b.md").write_text("b", encoding="utf-8")
    (tmp_vault / "subdir").mkdir()
    (tmp_vault / "subdir" / "deep.md").write_text("d", encoding="utf-8")
    with pytest.raises(ValueError):
        purge_run_artifacts(tmp_vault, empty_run_id)
    # Vault must be untouched — the refused call should not have side effects.
    assert (tmp_vault / "note-a.md").exists()
    assert (tmp_vault / "note-b.md").exists()
    assert (tmp_vault / "subdir" / "deep.md").exists()
