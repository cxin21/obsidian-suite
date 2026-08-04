"""Resolve the governed Vault context without mutating the Vault.

Path ownership is a security boundary: lexical prefixes are not enough when
case, symlinks, or Windows reparse points are involved, so callers receive a
context that can fail closed instead of guessing.
"""

import hashlib
import os
import stat
from dataclasses import dataclass
from typing import Iterable, Optional


_ENV_NAME = "OBSIDIAN_VAULT_PATH"


def _absolute(path: str) -> str:
    return os.path.normpath(os.path.abspath(os.path.expanduser(path)))


def _canonical(path: str) -> str:
    return os.path.normcase(os.path.realpath(_absolute(path)))


def _split_configured_roots(value: str) -> list[str]:
    """Parse both the historical comma format and the OS path-list format."""
    if not value:
        return []
    pieces = [piece for value_piece in value.split(",") for piece in [value_piece]]
    if os.pathsep != ",":
        pieces = [piece for value_piece in pieces for piece in value_piece.split(os.pathsep)]
    return [piece.strip() for piece in pieces if piece.strip()]


def _reparse_attributes(path: str) -> bool:
    if os.path.islink(path):
        return True
    isjunction = getattr(os.path, "isjunction", None)
    if callable(isjunction) and isjunction(path):
        return True
    try:
        attributes = os.lstat(path).st_file_attributes
    except (AttributeError, OSError):
        return False
    reparse_attribute = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return bool(attributes & reparse_attribute)


def _existing_ancestors(path: str) -> Iterable[str]:
    current = _absolute(path)
    pending = []
    while current and current not in pending:
        pending.append(current)
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    return reversed(pending)


def _path_is_reparse_free(path: str, *, require_exists: bool = False) -> bool:
    absolute = _absolute(path)
    if require_exists and not os.path.exists(absolute):
        return False
    checked = False
    for ancestor in _existing_ancestors(absolute):
        if not os.path.lexists(ancestor):
            continue
        checked = True
        if _reparse_attributes(ancestor):
            return False
    return checked or not require_exists


def _inside(target: str, root: str) -> bool:
    try:
        return os.path.commonpath((_canonical(target), root)) == root
    except ValueError:
        return False


def _discover_from_cwd(cwd: Optional[str]) -> Optional[str]:
    current = _absolute(cwd or os.getcwd())
    while True:
        if os.path.isdir(os.path.join(current, ".obsidian")):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            return None
        current = parent


def _configured_candidates(cwd: Optional[str] = None) -> tuple[list[str], str]:
    configured = os.environ.get(_ENV_NAME, "").strip()
    if configured:
        raw_roots = _split_configured_roots(configured)
        source = "env"
    else:
        discovered = _discover_from_cwd(cwd)
        raw_roots = [discovered] if discovered else []
        source = "cwd" if discovered else "none"

    candidates = []
    seen = set()
    for raw_root in raw_roots:
        absolute = _absolute(raw_root)
        identity = _canonical(absolute)
        if identity in seen:
            continue
        seen.add(identity)
        candidates.append(absolute)
    return candidates, source


def configured_vault_roots(*, cwd: Optional[str] = None) -> list[str]:
    """Return configured roots, preserving missing roots for diagnostics."""
    candidates, _ = _configured_candidates(cwd)
    return candidates


@dataclass(frozen=True)
class VaultContext:
    vault_id: Optional[str]
    root_abs: Optional[str]
    root_canonical: Optional[str]
    configuration_source: str
    configured: bool
    exists: bool
    is_reparse_free: bool
    ambiguity: tuple[str, ...]

    def is_vault_path(self, path: Optional[str]) -> bool:
        if not path or not self.root_canonical or self.ambiguity or not self.exists:
            return False
        if not self.is_reparse_free:
            return False
        absolute = _absolute(path)
        return _inside(absolute, self.root_canonical) and _path_is_reparse_free(absolute)

    def classify_path(self, path: Optional[str]) -> str:
        return "governed" if self.is_vault_path(path) else "external"

    def scope_of(self, path: Optional[str]) -> str:
        return self.classify_path(path)

    def vault_root_of(self, path: Optional[str]) -> Optional[str]:
        return self.root_abs if self.is_vault_path(path) else None


def resolve_vault_context(
    targets: Optional[list[str]] = None,
    *,
    cwd: Optional[str] = None,
) -> VaultContext:
    """Resolve one unambiguous context for the supplied targets.

    A target may select exactly one configured root. Multiple roots without a
    target, overlapping roots, and unsafe/reparse roots are never guessed.
    """
    candidates, source = _configured_candidates(cwd)
    configured = bool(candidates)
    normalized_targets = [_absolute(target) for target in (targets or []) if target]
    ambiguity = []
    selected = None

    if not candidates:
        ambiguity.append("vault_not_configured")
    elif normalized_targets:
        matching = [
            root for root in candidates
            if all(_inside(target, _canonical(root)) for target in normalized_targets)
        ]
        if len(matching) == 1:
            selected = matching[0]
        elif not matching:
            ambiguity.append("target_outside_configured_vaults")
        else:
            ambiguity.append("ambiguous_target_vault")
    elif len(candidates) == 1:
        selected = candidates[0]
    else:
        ambiguity.append("ambiguous_vault_configuration")

    if selected is None:
        return VaultContext(
            vault_id=None,
            root_abs=None,
            root_canonical=None,
            configuration_source=source,
            configured=configured,
            exists=False,
            is_reparse_free=False,
            ambiguity=tuple(sorted(set(ambiguity))),
        )

    root_abs = _absolute(selected)
    root_canonical = _canonical(root_abs)
    exists = os.path.isdir(root_abs)
    is_reparse_free = _path_is_reparse_free(root_abs, require_exists=True)
    if exists and not is_reparse_free:
        ambiguity.append("reparse_point_in_vault_path")
    vault_id = "vault-" + hashlib.sha256(root_canonical.encode("utf-8")).hexdigest()[:16]
    return VaultContext(
        vault_id=vault_id,
        root_abs=root_abs,
        root_canonical=root_canonical,
        configuration_source=source,
        configured=configured,
        exists=exists,
        is_reparse_free=is_reparse_free,
        ambiguity=tuple(sorted(set(ambiguity))),
    )
