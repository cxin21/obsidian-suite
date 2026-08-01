# Continuous Integration

The obsidian-suite plugin runs four CI commands on push, on both Windows and Linux.

## Commands

```bash
py -3 -m ruff check hooks tests
py -3 -m black --check --line-length 100 hooks tests
py -3 -m pytest --cov=hooks/lib --cov-report=term --cov-fail-under=80 -q
py -3 -m pytest tests/contract -q
```

Coverage threshold `--cov-fail-under=80` is enforced. Branch coverage is enabled via `[tool.coverage.run].branch = true` in `pyproject.toml`.

## Workflow File

`.github/workflows/test.yml` runs the four commands on `windows-latest` and `ubuntu-latest` runners. The publish step is intentionally commented out; publishing requires explicit human action through `comfy node publish` or a manual GitHub release.

## Local Reproduction

```bash
pip install -e ".[dev]"
ruff check hooks tests
black --check --line-length 100 hooks tests
pytest --cov=hooks/lib --cov-report=term --cov-fail-under=80 -q
pytest tests/contract -q
```

## Skipped Tests

Two platform-specific tests are intentionally skipped:

- `tests/unit/test_canonical_path.py::test_symlink_escape_rejected` requires filesystem symlink privileges (Windows: admin or Developer Mode).
- `tests/unit/test_ticket_store.py::test_state_dir_permissions_owner_only` requires POSIX chmod semantics (skipped on Windows).