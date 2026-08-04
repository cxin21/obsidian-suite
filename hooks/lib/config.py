"""Backward-compatible configuration facade backed by :mod:`vault_context`."""

import os

import vault_context


_vaults_cache = None


def _normalize(p):
    return os.path.abspath(os.path.expanduser(p)).replace("\\", "/").rstrip("/")


def reset_cache():
    global _vaults_cache
    _vaults_cache = None


def resolve_vaults():
    global _vaults_cache
    env_val = os.environ.get("OBSIDIAN_VAULT_PATH", "").strip()
    cache_key = (env_val, os.path.abspath(os.getcwd()))
    if _vaults_cache is not None and _vaults_cache[0] == cache_key:
        return list(_vaults_cache[1])
    roots = [_normalize(root) for root in vault_context.configured_vault_roots()]
    _vaults_cache = (cache_key, roots)
    return list(roots)


def _discover_from_cwd():
    discovered = vault_context._discover_from_cwd(None)
    return _normalize(discovered) if discovered else None


def is_vault_path(path):
    if not path:
        return False
    return vault_context.resolve_vault_context([path]).is_vault_path(path)


def vault_root_of(path):
    if not path:
        return None
    root = vault_context.resolve_vault_context([path]).vault_root_of(path)
    return _normalize(root) if root else None
