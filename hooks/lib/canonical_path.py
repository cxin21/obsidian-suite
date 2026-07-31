r"""Canonical path normalization, containment, and vault classification.

Single source of truth for path semantics across the obsidian-suite plugin.
Per the plan's Global Constraints:

- All path comparisons go through this module — never raw substring checks
  against vault names like ``"ObsidianWorkSpace"``.
- Forward ``/`` and back ``\\`` separators are equivalent in the canonical
  form.
- On Windows, comparison is case-insensitive (``str.casefold()``).
- ``.`` and ``..`` segments are collapsed by ``os.path.normpath``.
- Symlink escapes are rejected via ``Path.resolve()``.
- ``.obsidian/`` is a separate ``VAULT_INTERNAL`` category; not formal / artifact.
- Artifact filename matching is ``fnmatch.fnmatch`` on the basename only,
  never against the directory portion of the path.

The two top-level operations are:

- :func:`normalize` — turn any path string into a :class:`CanonicalPath`.
- :func:`classify` — bucket a canonical path into a :class:`VaultCategory`.

:func:`is_within` is the symlink-aware containment check used by both
``classify`` (against the configured vault root) and tests.
"""

from __future__ import annotations

import fnmatch
import os
import sys
from dataclasses import dataclass
from enum import Enum

# `WindowsPath` / `PosixPath` are part of the public-surface type hint contract
# advertised by the brief even though the implementation only needs `Path`.
# Re-exported so callers that import from this module see both classes.
from pathlib import Path, PosixPath, WindowsPath  # noqa: F401

# ---------------------------------------------------------------------------
# Platform / module-level constants
# ---------------------------------------------------------------------------

IS_WINDOWS: bool = sys.platform == "win32"

# Module-level vault root. ``configure_vault_root`` is the only legitimate
# writer; tests reset it via the ``_VAULT_ROOT`` attribute (see conftest.py).
_VAULT_ROOT: CanonicalPath | None = None


# Artifact filename patterns. Matched against the filename component only
# (never against the directory portion). Extend as new artifact kinds land.
ARTIFACT_FILENAME_PATTERNS: tuple[str, ...] = (
    ".link-suggestions-*",
    ".lifecycle-move-proposal-*",
    ".lifecycle-merge-plan-*",
    ".lifecycle-report-*",
)


# ---------------------------------------------------------------------------
# Public surface
# ---------------------------------------------------------------------------


class VaultCategory(Enum):
    """Taxonomy of canonical paths relative to a configured vault root."""

    NON_VAULT = "non_vault"
    VAULT_FORMAL = "vault_formal"
    VAULT_ARTIFACT = "vault_artifact"
    VAULT_INTERNAL = "vault_internal"


@dataclass(frozen=True)
class CanonicalPath:
    """A normalized path with both the original and canonical forms.

    Attributes:
        raw:       The original input string, preserved verbatim so callers
                   can correlate logs and diagnostics back to user input.
        canonical: Normalized form — forward slashes; lower-case on Windows.
                   Safe for string-equality and string-prefix containment
                   checks. For symlink-aware containment, use
                   :func:`is_within`.
    """

    raw: str
    canonical: str


def normalize(path: str) -> CanonicalPath:
    """Normalize a path string into a :class:`CanonicalPath`.

    - Resolves ``.`` and ``..`` segments via :func:`os.path.normpath`.
    - Converts backslashes to forward slashes.
    - On Windows, applies :meth:`str.casefold` so case-insensitive
      comparison works.

    The canonical form is suitable for string-based containment checks.
    For symlink-aware checks, use :func:`is_within` instead of string prefix
    matching.
    """
    # os.path.normpath handles '.' / '..' segments and converts separators
    # per the running platform. On Windows this also collapses runs of '\'.
    normalized = os.path.normpath(path)
    # Canonical form is forward-slash regardless of host OS so downstream
    # code does not have to special-case '\\'.
    canonical = normalized.replace("\\", "/")
    if IS_WINDOWS:
        canonical = canonical.casefold()
    return CanonicalPath(raw=path, canonical=canonical)


def configure_vault_root(absolute_root: Path) -> None:
    """Set the module-level vault root for subsequent :func:`classify` calls.

    The root must be an absolute path. After this call, :func:`classify`
    recognizes paths inside this root as ``VAULT_FORMAL`` /
    ``VAULT_ARTIFACT`` / ``VAULT_INTERNAL``, depending on directory and
    filename.

    The configured root is stored as a :class:`CanonicalPath` so subsequent
    containment checks can compare canonicals directly.
    """
    global _VAULT_ROOT
    if not isinstance(absolute_root, Path):
        raise TypeError(f"vault root must be a pathlib.Path, got {type(absolute_root).__name__}")
    if not absolute_root.is_absolute():
        raise ValueError(f"vault root must be absolute, got {absolute_root!r}")
    _VAULT_ROOT = normalize(str(absolute_root))


def classify(canonical: CanonicalPath) -> VaultCategory:
    """Classify a canonical path into a :class:`VaultCategory`.

    Order of checks matters:

    1. **Filename artifact check first** — if the basename matches an
       artifact pattern, return ``VAULT_ARTIFACT`` when the path is within
       the configured vault, else ``NON_VAULT``. This rule takes precedence
       over directory-based classification so a formal-looking path like
       ``00-Inbox/processed/.link-suggestions-x.md`` is correctly classified
       as an artifact, not a formal note (the brief is explicit about this:
       no path-prefix shortcut).
    2. **Outside the vault** → ``NON_VAULT``.
    3. **``\\.obsidian/`` directory** → ``VAULT_INTERNAL``.
    4. **Otherwise** → ``VAULT_FORMAL``.

    Returns ``NON_VAULT`` if no vault root has been configured.
    """
    if _VAULT_ROOT is None:
        return VaultCategory.NON_VAULT

    # Filename is the last ``/``-separated component.
    filename = canonical.canonical.rsplit("/", 1)[-1]

    # 1. Artifact filename takes precedence — even if the directory is a
    #    formal-note area (e.g. ``00-Inbox/processed/``), a basename
    #    matching an artifact pattern is VAULT_ARTIFACT.
    if is_artifact_filename(filename):
        if _is_within_vault(canonical):
            return VaultCategory.VAULT_ARTIFACT
        return VaultCategory.NON_VAULT

    # 2. Outside the vault (symlink-aware).
    if not _is_within_vault(canonical):
        return VaultCategory.NON_VAULT

    # 3. .obsidian internal directory.
    if ".obsidian" in canonical.canonical.split("/"):
        return VaultCategory.VAULT_INTERNAL

    # 4. Default: formal note within the vault.
    return VaultCategory.VAULT_FORMAL


def is_within(child: CanonicalPath, parent: CanonicalPath) -> bool:
    """Return whether ``child`` is contained within ``parent``.

    Symlink-aware via :meth:`pathlib.Path.resolve`: a symlink that lives
    inside ``parent`` but whose target resolves outside ``parent`` returns
    ``False``. Both inputs must be absolute (callers should pass paths
    through :func:`normalize` first, which preserves the original ``raw``
    verbatim, then pass that ``raw`` to :class:`pathlib.Path`).

    Falls back to canonical-string comparison if :meth:`Path.resolve` raises
    (e.g. unusual filesystem conditions). The fallback still rejects ``..``
    because ``normalize`` has already collapsed them.
    """
    try:
        child_resolved = _resolve_norm(child.raw)
        parent_resolved = _resolve_norm(parent.raw)
    except (OSError, RuntimeError, ValueError):
        return _canonical_within(child.canonical, parent.canonical)

    if child_resolved == parent_resolved:
        return True
    prefix = parent_resolved.rstrip("/") + "/"
    return child_resolved.startswith(prefix)


def is_artifact_filename(filename: str) -> bool:
    """Return whether ``filename`` (basename only) matches an artifact pattern.

    Matched with :func:`fnmatch.fnmatch` against the filename component
    only — the full path is never examined here, so a write to
    ``00-Inbox/processed/.link-suggestions-x.md`` is still classified as an
    artifact by :func:`classify`, even though the directory is a formal-note
    area. This is the rule the brief mandates to prevent a path-prefix
    shortcut from letting artifact filenames masquerade as formal notes.
    """
    return any(fnmatch.fnmatch(filename, pattern) for pattern in ARTIFACT_FILENAME_PATTERNS)


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------


def _is_within_vault(canonical: CanonicalPath) -> bool:
    """Return whether ``canonical`` is inside the configured vault root."""
    if _VAULT_ROOT is None:
        return False
    return is_within(canonical, _VAULT_ROOT)


def _resolve_norm(raw: str) -> str:
    """Resolve ``raw`` via :meth:`Path.resolve` and normalize the result.

    The result is lower-cased + forward-slashed via :func:`_norm` so
    symlink-aware comparisons are case-consistent on Windows.
    """
    return _norm(str(Path(raw).resolve()))


def _norm(path: str) -> str:
    """Lower-case + forward-slash, platform-appropriate.

    On Windows, drive letters and path components are case-insensitive; the
    canonical form must compare equal regardless of input case. On POSIX,
    paths are case-sensitive and the canonical form preserves case.
    """
    out = path.replace("\\", "/")
    if IS_WINDOWS:
        out = out.casefold()
    return out


def _canonical_within(child_canonical: str, parent_canonical: str) -> bool:
    """String-based containment fallback when :meth:`Path.resolve` fails."""
    if child_canonical == parent_canonical:
        return True
    prefix = parent_canonical.rstrip("/") + "/"
    return child_canonical.startswith(prefix)
