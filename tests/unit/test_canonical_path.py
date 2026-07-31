"""P1.1 — RED tests for the canonical path module.

Per task-P1.1-brief.md and the plan's Global Constraints, ``hooks.lib.canonical_path``
is the single source of truth for path normalization, containment, and
``.obsidian`` classification across the obsidian-suite plugin.

Eight required tests cover (exact names mandated by the brief):

1. ``test_normalize_forward_and_back_slashes_equivalent`` — POSIX ``/`` and
   Windows ``\\`` separators normalize to the same canonical form.
2. ``test_windows_case_insensitive_compare`` — ``D:/Vault`` and ``D:/vault``
   yield identical canonicals on Windows.
3. ``test_dot_segments_resolved`` — ``.`` and ``..`` segments are collapsed
   by ``os.path.normpath``.
4. ``test_containment_resolves_parent_before_check`` — ``is_within`` resolves
   dot segments in the child before comparing to the parent.
5. ``test_traversal_rejected`` — a child whose dot segments escape the parent
   is rejected (``is_within`` returns ``False``).
6. ``test_symlink_escape_rejected`` — a symlink inside the vault pointing
   outside is rejected.
7. ``test_obsidian_internal_dir_recognized`` — ``.obsidian/foo.md`` classifies
   as ``VAULT_INTERNAL``, not ``VAULT_FORMAL``.
8. ``test_artifact_prefix_not_whitelist_for_formal`` — even though
   ``00-Inbox/processed/`` is a formal-note directory, a write to
   ``.link-suggestions-x.md`` is classified as ``VAULT_ARTIFACT`` because the
   artifact filename check takes precedence over the directory-based
   classification. The brief is explicit: no path-prefix shortcut.

Hard rules pinned by the plan's Global Constraints and the brief:

- Canonical containment, never substring "ObsidianWorkSpace" in path.
- Windows backslash and POSIX slash equivalent.
- Windows case-insensitive comparison.
- Reject ``.`` and ``..`` traversal; reject symlink escapes via ``Path.resolve()``.
- ``.obsidian/`` is a separate ``VAULT_INTERNAL`` category; not formal/artifact.
- Artifact filename matching (``fnmatch.fnmatch``) is on the filename
  component only, NOT path prefix.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hooks.lib import canonical_path
from hooks.lib.canonical_path import (
    VaultCategory,
    classify,
    configure_vault_root,
    is_artifact_filename,
    is_within,
    normalize,
)


@pytest.fixture(autouse=True)
def _reset_vault_root() -> None:
    """Each test starts and ends with an unconfigured vault root.

    Tests that need a vault root call ``configure_vault_root`` explicitly.
    Resetting after each test prevents cross-test bleed of the module-level
    ``_VAULT_ROOT`` global.
    """
    canonical_path._VAULT_ROOT = None
    yield
    canonical_path._VAULT_ROOT = None


# ---------------------------------------------------------------------------
# 1. normalize: forward and back slashes equivalent
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_normalize_forward_and_back_slashes_equivalent() -> None:
    """`D:/Vault/foo.md` and `D:\\Vault\\foo.md` produce identical canonicals."""
    forward = normalize("D:/Vault/foo/bar.md")
    back = normalize("D:\\Vault\\foo\\bar.md")
    assert forward.canonical == back.canonical
    # Canonical form uses forward slash (no backslashes remain)
    assert "/" in forward.canonical
    assert "\\" not in forward.canonical
    # Raw input is preserved verbatim so callers can still correlate
    assert forward.raw == "D:/Vault/foo/bar.md"
    assert back.raw == "D:\\Vault\\foo\\bar.md"


# ---------------------------------------------------------------------------
# 2. normalize: Windows case-insensitive compare
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_windows_case_insensitive_compare() -> None:
    """On Windows, drive letters and path components are case-insensitive."""
    upper = normalize("D:/Vault/foo/bar.md")
    lower = normalize("D:/vault/foo/bar.md")
    mixed = normalize("D:/VAULT/Foo/Bar.md")
    assert upper.canonical == lower.canonical == mixed.canonical


# ---------------------------------------------------------------------------
# 3. normalize: dot segments resolved
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_dot_segments_resolved() -> None:
    """``./`` and ``../`` segments are collapsed by ``os.path.normpath``."""
    result = normalize("D:/Vault/foo/./bar/../baz.md")
    # No ``..`` or ``.`` segments remain in the canonical form
    assert ".." not in result.canonical
    assert "/./" not in result.canonical
    assert "/../" not in result.canonical
    # The resolved path is ``D:/Vault/foo/baz.md`` (or its casefolded form)
    assert result.canonical.endswith(
        "/foo/baz.md"
    ), f"expected canonical to end with /foo/baz.md, got {result.canonical!r}"


# ---------------------------------------------------------------------------
# 4. is_within: resolves parent before check
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_containment_resolves_parent_before_check() -> None:
    """A child with dot segments that resolves inside the parent is within."""
    parent = normalize("D:/Vault")
    child = normalize("D:/Vault/foo/../foo/bar.md")
    assert is_within(child, parent)


# ---------------------------------------------------------------------------
# 5. classify / is_within: traversal rejected
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_traversal_rejected(tmp_path: Path) -> None:
    """A path with ``..`` segments that escape the vault is rejected.

    Per the brief, ``D:/Vault/../etc/passwd`` is the canonical example. The
    canonical form is normalized, but the underlying filesystem location
    (resolved via ``Path.resolve()``) lives outside the vault, so
    ``is_within`` returns ``False`` and ``classify`` returns ``NON_VAULT``.
    """
    vault = tmp_path / "vault"
    vault.mkdir()
    # A file alongside the vault (i.e., not inside it). We construct an
    # explicit ``vault / .. / sibling`` traversal so the resolved filesystem
    # location is clearly outside the vault root.
    sibling = tmp_path / "sibling"
    sibling.mkdir()
    target_file = sibling / "secret.md"
    target_file.write_text("nope", encoding="utf-8")

    # Build the raw path using ``..`` traversal: vault/../sibling/secret.md
    target_raw = str(vault / ".." / "sibling" / "secret.md")
    target = normalize(target_raw)

    configure_vault_root(vault)
    vault_canonical = normalize(str(vault))

    # is_within must reject: resolved filesystem path is outside vault
    assert not is_within(target, vault_canonical), (
        f"is_within must reject {target.canonical!r} as outside vault "
        f"{vault_canonical.canonical!r}"
    )
    # classify must also report NON_VAULT
    assert classify(target) == VaultCategory.NON_VAULT


# ---------------------------------------------------------------------------
# 6. classify / is_within: symlink escape rejected
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_symlink_escape_rejected(tmp_path: Path) -> None:
    """A symlink inside the vault that points outside must be rejected.

    Setup: create a vault, an outside directory, and a symlink inside the
    vault pointing at the outside directory. Accessing the outside file
    through the symlink must NOT classify as inside the vault, because
    ``Path.resolve()`` follows the symlink.
    """
    # Real directory outside the vault
    outside = tmp_path / "outside"
    outside.mkdir()
    secret = outside / "secret.md"
    secret.write_text("nope", encoding="utf-8")

    # Vault root
    vault = tmp_path / "vault"
    vault.mkdir()

    # Symlink inside vault pointing outside
    link = vault / "escape"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlinks not supported on this platform: {exc}")

    configure_vault_root(vault)
    vault_canonical = normalize(str(vault))

    # A path accessed via the symlink. After Path.resolve() the symlink
    # is followed, so the resolved filesystem location is in `outside`,
    # not in `vault`. classify and is_within must both reject.
    target_raw = str(link / "secret.md")
    target = normalize(target_raw)

    assert classify(target) == VaultCategory.NON_VAULT, (
        f"classify must reject symlinked path {target_raw!r}; "
        f"raw canonical={target.canonical!r}"
    )
    assert not is_within(target, vault_canonical), (
        f"is_within must reject symlinked path {target.canonical!r} "
        f"as outside vault {vault_canonical.canonical!r}"
    )


# ---------------------------------------------------------------------------
# 7. classify: .obsidian internal directory
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_obsidian_internal_dir_recognized(tmp_path: Path) -> None:
    """``D:/Vault/.obsidian/foo.md`` classifies as ``VAULT_INTERNAL``."""
    vault = tmp_path / "Vault"
    vault.mkdir()
    obsidian_dir = vault / ".obsidian"
    obsidian_dir.mkdir()
    target_file = obsidian_dir / "foo.md"
    target_file.write_text("plugins: []\n", encoding="utf-8")

    configure_vault_root(vault)
    target = normalize(str(target_file))

    assert (
        classify(target) == VaultCategory.VAULT_INTERNAL
    ), f".obsidian/foo.md must classify as VAULT_INTERNAL, got {classify(target)!r}"
    # Symmetry: the inverse — a non-.obsidian file in the same vault —
    # classifies as VAULT_FORMAL (defends against accidental catch-all).
    formal_target = normalize(str(vault / "00-Inbox" / "note.md"))
    assert classify(formal_target) == VaultCategory.VAULT_FORMAL


# ---------------------------------------------------------------------------
# 8. classify: artifact filename takes precedence over formal directory
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_artifact_prefix_not_whitelist_for_formal(tmp_path: Path) -> None:
    """A write to ``00-Inbox/processed/.link-suggestions-x.md`` is VAULT_ARTIFACT.

    The directory ``00-Inbox/processed/`` is a formal-note directory, but the
    artifact filename check takes precedence: a file matching
    ``.link-suggestions-*`` is classified as ``VAULT_ARTIFACT``, not
    ``VAULT_FORMAL``. This guards against a path-prefix shortcut that
    would otherwise let a forged ".link-suggestions" filename inside a
    formal directory bypass the artifact category.
    """
    vault = tmp_path / "Vault"
    vault.mkdir()
    processed_dir = vault / "00-Inbox" / "processed"
    processed_dir.mkdir(parents=True)
    target_file = processed_dir / ".link-suggestions-x.md"
    target_file.write_text("kind: link-suggestions\n", encoding="utf-8")

    configure_vault_root(vault)
    target = normalize(str(target_file))

    # Helper sanity: the filename matches an artifact pattern (fnmatch on
    # the basename only — the directory is not consulted here).
    assert is_artifact_filename(
        ".link-suggestions-x.md"
    ), "is_artifact_filename must recognize .link-suggestions-x.md as an artifact"

    # Critical assertion: classify returns VAULT_ARTIFACT despite the
    # formal-note directory. If this returns VAULT_FORMAL, a forged
    # artifact could masquerade as a formal note in the pre-write guard.
    assert classify(target) == VaultCategory.VAULT_ARTIFACT, (
        f"artifact filename must override formal directory classification; "
        f"got {classify(target)!r} for {target.canonical!r}"
    )
    # And, mirror: a sibling with a non-artifact filename in the same
    # formal directory classifies as VAULT_FORMAL (defends against an
    # over-broad artifact rule that would tag everything as artifact).
    sibling = processed_dir / "decision-2026-07-31.md"
    sibling.write_text("---\ntitle: ok\n---\n", encoding="utf-8")
    sibling_canonical = normalize(str(sibling))
    assert classify(sibling_canonical) == VaultCategory.VAULT_FORMAL
