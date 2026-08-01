"""Vault 路径解析：OBSIDIAN_VAULT_PATH env → cwd 向上找 .obsidian/ → 空。"""
import os

_vaults_cache = None

def _normalize(p):
    return os.path.abspath(os.path.expanduser(p)).replace("\\", "/").rstrip("/")

def reset_cache():
    global _vaults_cache
    _vaults_cache = None

def resolve_vaults():
    global _vaults_cache
    if _vaults_cache is not None:
        return _vaults_cache
    env_val = os.environ.get("OBSIDIAN_VAULT_PATH", "").strip()
    if env_val:
        _vaults_cache = [_normalize(p) for p in env_val.split(",") if p.strip()]
        return _vaults_cache
    discovered = _discover_from_cwd()
    _vaults_cache = [discovered] if discovered else []
    return _vaults_cache

def _discover_from_cwd():
    cur = os.path.abspath(os.getcwd())
    while True:
        if os.path.isdir(os.path.join(cur, ".obsidian")):
            return _normalize(cur)
        parent = os.path.dirname(cur)
        if parent == cur:
            return None
        cur = parent

def is_vault_path(path):
    if not path:
        return False
    normalized = _normalize(path)
    for vault in resolve_vaults():
        if normalized == vault or normalized.startswith(vault + "/"):
            return True
    return False

def vault_root_of(path):
    if not path:
        return None
    normalized = _normalize(path)
    for vault in resolve_vaults():
        if normalized == vault or normalized.startswith(vault + "/"):
            return vault
    return None
