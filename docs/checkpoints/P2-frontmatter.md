# Checkpoint P2-frontmatter — frontmatter schema, parser, validators, renderers

> Created by Task P2.1 + P2.2. `hooks.lib.frontmatter` is now the single
> source of truth for parsing the leading YAML frontmatter block on
> obsidian-suite notes and artifacts, validating the raw dict into a
> typed DTO, and rendering the DTO back to a parseable leading-block
> string.

## Public surface landed (per `task-P2.2-brief.md`)

```python
@dataclass(frozen=True)
class FormalNote:
    title: str
    created: date
    updated: date
    tags: tuple[str, ...]
    source: str
    status: Literal["draft", "active", "archived"]
    okm: Literal["dated", "timeless", "pointer"]
    valid_until: date
    confidence: Literal["low", "medium", "high"]
    written_by: str

@dataclass(frozen=True)
class Artifact:
    artifact: str
    kind: str
    target: str  # vault-relative POSIX path
    created: date

def parse_leading_frontmatter(content: str) -> dict[str, Any]: ...
def validate_formal(raw: dict[str, Any]) -> FormalNote: ...
def validate_artifact(raw: dict[str, Any]) -> Artifact: ...
def render_formal(note: FormalNote, body: str) -> str: ...
def render_artifact(artifact: Artifact, body: str) -> str: ...
```

## Diagnostic codes

| Code | Meaning |
| --- | --- |
| `OSW-001` | invalid YAML at head (PyYAML parse error) |
| `OSW-002` | missing or wrong-typed field (incl. non-`YYYY-MM-DD` dates) |
| `OSW-003` | field value out of allowed enum set (`status`, `okm`, `confidence`) |
| `OSW-004` | body-only `okm:` detected (outside leading frontmatter block) |
| `OSW-005` | cross-type mismatch (defined; full semantics land in P3/P4) |
| `OSW-201` | invalid Windows filename characters in artifact `target` |

`FrontmatterError` is the public exception; every diagnostic surfaces
on `err.code` so callers can branch without parsing the message.

## Test outcome (post-P2.2)

`tests/unit/test_frontmatter.py` — 19 tests RED→GREEN:

- 10 named tests per the brief (parses leading block only, body `okm:`
  is not metadata, formal note schema, date format, +90 days default,
  artifact schema, YAML special characters safe, Chinese title unicode
  safe, invalid filename chars rejected, cross-type rejection).
- 9 extras locking the diagnostic-code surface (`OSW-001`, `OSW-002`,
  `OSW-003` × 3, `OSW-201` × 6, `FrontmatterError.code` attribute,
  `render_formal` / `render_artifact` round-trip).

Full suite: 60 passed, 1 skipped (Windows symlink requires admin;
pre-existing skip from P1, unchanged).

```
tests\unit\test_canonical_path.py .....s........                         [ 22%]
tests\unit\test_frontmatter.py ...................                       [ 54%]
tests\unit\test_p0_2_conftest.py ........................                [ 93%]
tests\unit\test_p0_imports.py ...                                        [ 98%]
tests\unit\test_p0_smoke.py .                                            [100%]

60 passed, 1 skipped in 0.55s
```

## Lint + format

```
$ python -m ruff check hooks/lib/frontmatter.py tests/unit/test_frontmatter.py
All checks passed!

$ python -m black --check --line-length 100 hooks/lib/frontmatter.py tests/unit/test_frontmatter.py
All done!
```

## Behavior notes

- **Leading block only** — `parse_leading_frontmatter` returns the
  parsed dict from the leading `---\n...\n---\n` block; a second YAML
  block in the body is silently ignored. The first block must be a
  YAML mapping; a non-mapping block (e.g. a leading scalar) is treated
  as empty frontmatter, not an error.
- **Body-only `okm:`** — `OSW-004` is raised by
  `parse_leading_frontmatter` whenever a top-level `okm: ...` line
  appears in the body (post-leading-block). This integrates
  `detect_body_okm` into the parser so callers do not need to wire
  it themselves.
- **Date strictness** — `_DATE_RE = ^\d{4}-\d{2}-\d{2}$`. Anything else
  (`2026/08/01`, `yesterday`, ISO 8601 with time) raises `OSW-002`.
- **+90 days default** — `valid_until` defaults to `created + 90 days`
  when absent or `None` in the raw dict. The constant
  `VALID_UNTIL_DEFAULT_DAYS = 90` documents the contract.
- **Artifact `target`** — forward slashes only; backslashes raise
  `OSW-002` (wrong separator for a POSIX path). Invalid Windows
  filename characters `? * : < > |` raise `OSW-201`. The check is
  run via `_check_invalid_filename_chars`.
- **Cross-type rejection (schema-level)** — the brief is explicit
  that full cross-type semantics land in P3/P4; the schema-level lock
  here is `OSW-002` when a formal-note ticket is fed to
  `validate_artifact` (the formal-only fields are not part of the
  artifact schema, so the missing-required-field check fires first).
- **Renderers** — `render_formal` and `render_artifact` emit a block
  of the form `---\n<yaml>\n---\n<body>` via `yaml.safe_dump` with
  `sort_keys=False` and `allow_unicode=True`. Re-parse + round-trip
  is locked by `test_render_formal_produces_parseable_block` and
  `test_render_artifact_produces_parseable_block`.

## Open items parked (not blocking P2 close)

- `OSW-005` cross-type mismatch detection — the code constant is
  defined; the actual cross-type *semantics* (formal-note ticket
  attached to an artifact; lifecycle move that violates the formal/
  artifact contract) live in P3 (ticket store) and P4 (deterministic
  writer). The schema-level test only asserts `OSW-002` at parse
  time, per the brief.
- The brief mentions `OSW-005` is raised by a "cross-type detection"
  function. Today the public surface raises `OSW-002` for the
  schema-level case; the dedicated `OSW-005` raises live where the
  ticket and the artifact meet (P3 / P4), not in the schema module.
