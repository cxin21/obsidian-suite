# Checkpoint P0-harness — pytest harness ready for Phase P1

> Created by Task P0.3. The harness (pyproject.toml + `tests/conftest.py`) now
> hosts a working test suite. The RED→GREEN loop is operational; subsequent
> phases (P1+, etc.) can drop tests under `tests/unit/` and rely on the shared
> fixtures from `tests/conftest.py`.

## `pytest --collect-only` output

```text
============================= test session starts =============================
platform win32 -- Python 3.12.10, pytest-9.1.1, pluggy-1.6.0
rootdir: C:\Users\11245\.claude\worktrees\obsidian-suite-full-migration
configfile: pyproject.toml
testpaths: tests
plugins: anyio-4.13.0, hydra-core-1.3.3, asyncio-1.4.0, cov-7.1.0
collected 28 items

<Dir obsidian-suite-full-migration>
  <Dir tests>
    <Dir unit>
      <Module test_p0_2_conftest.py>
        <Function test_repo_root_returns_absolute_path>
        <Function test_repo_root_resolves_consistently>
        <Function test_fixtures_dir_is_tests_fixtures_under_repo_root>
        <Function test_fixtures_dir_contains_hook_input_subdir>
        <Function test_tmp_vault_is_an_existing_directory>
        <Function test_tmp_vault_is_writable>
        <Function test_tmp_vault_per_test_isolation>
        <Function test_isolated_run_id_is_non_empty_string>
        <Function test_isolated_run_id_starts_with_test_name>
        <Function test_isolated_run_id_has_salt_suffix>
        <Function test_isolated_run_id_unique_across_tests>
        <Function test_hook_stdin_loads_sample_json[sample]>
        <Function test_hook_stdin_payload_is_json_identical[sample]>
        <Function test_purge_run_artifacts_succeeds_inside_vault>
        <Function test_purge_run_artifacts_is_recursive>
        <Function test_purge_run_artifacts_leaves_unrelated_files_alone>
        <Function test_purge_run_artifacts_refuses_parent_traversal>
        <Function test_purge_run_artifacts_refuses_absolute_path_run_id>
        <Function test_purge_run_artifacts_idempotent_on_missing_vault>
        <Function test_purge_run_artifacts_refuses_empty_run_id[empty]>
        <Function test_purge_run_artifacts_refuses_empty_run_id[spaces]>
        <Function test_purge_run_artifacts_refuses_empty_run_id[tab]>
        <Function test_purge_run_artifacts_refuses_empty_run_id[newline]>
        <Function test_purge_run_artifacts_refuses_empty_run_id[mixed-whitespace]>
      <Module test_p0_imports.py>
        <Function test_hooks_installed_as_package>
        <Function test_hooks_import_works_from_outside_repo>
        <Function test_hooks_lib_subpackage_importable>
      <Module test_p0_smoke.py>
        <Function test_pytest_runs>

========================= 28 tests collected in 0.03s =========================
```

## Installed dev dependencies

```
black           26.5.1
coverage        7.15.2
pytest          9.1.1
pytest-asyncio  1.4.0
pytest-cov      7.1.0
PyYAML          6.0.3
ruff            0.15.20
```

Declared in `pyproject.toml [project.optional-dependencies] dev`:
`pytest>=8`, `pytest-cov`, `coverage[toml]`, `pyyaml`, `ruff`, `black`.

## Markers registered (pyproject.toml)

| Marker | Purpose |
|---|---|
| `unit` | fast in-process unit tests (no filesystem side effects beyond tmp dirs) |
| `contract` | interface / API contract tests |
| `scenario` | end-to-end scenario tests using fixtures |
| `isolated_vault` | tests that require an isolated Obsidian vault (sandbox copy) |

## Test outcome (post-P0.3)

```
27 passed, 1 failed in 0.52s
   FAILED tests/unit/test_p0_imports.py::test_hooks_lib_subpackage_importable
   (forward-looking P0.1 test; awaits P1.x to ship hooks/lib/)
```

The single failure is the pre-existing `test_hooks_lib_subpackage_importable`
RED that P0.1 deliberately left behind as a sentinel for `hooks/lib/` landing
in P1.1. No new regressions introduced by P0.3.
