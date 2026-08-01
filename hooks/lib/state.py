"""Per-session skill marker + write log。原子写、有界、TTL。"""
import hashlib, json, os, time

_STATE_DIR = os.environ.get("OBSIDIAN_SUITE_STATE_DIR") or os.path.join(
    os.path.expanduser("~"), ".config", "obsidian-suite")
SKILL_MARKER_TTL = float(os.environ.get("OBSIDIAN_SKILL_MARKER_TTL", "300"))
SESSION_TIMEOUT = 30 * 60
MAX_WRITES = 200

def set_state_dir(d):
    global _STATE_DIR
    _STATE_DIR = d

def _session_key():
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID") or os.environ.get("CLAUDE_SESSION_ID") or ""
    if sid:
        return "sid-" + hashlib.sha256(sid.encode("utf-8")).hexdigest()[:16]
    tx = os.environ.get("CLAUDE_TRANSCRIPT_PATH") or ""
    if tx:
        return "tx-" + hashlib.sha256(os.path.abspath(tx).lower().encode("utf-8")).hexdigest()[:16]
    return "cwd-" + hashlib.sha256(os.path.abspath(os.getcwd()).lower().encode("utf-8")).hexdigest()[:16]

def _state_file():
    return os.path.join(_STATE_DIR, "state-" + _session_key() + ".json")

def load_state():
    sf = _state_file()
    try:
        if os.path.exists(sf):
            with open(sf, encoding="utf-8") as f:
                state = json.load(f)
            if time.time() - state.get("last_active", 0) > SESSION_TIMEOUT:
                try:
                    os.remove(sf)
                except OSError:
                    pass
                return {"skill_marker_at": 0, "writes": [], "last_active": time.time()}
            return state
    except Exception:
        pass
    return {"skill_marker_at": 0, "writes": [], "last_active": time.time()}

def save_state(state):
    sf = _state_file()
    try:
        os.makedirs(_STATE_DIR, exist_ok=True)
        state["last_active"] = time.time()
        tmp = sf + ".tmp." + str(os.getpid())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f)
        os.replace(tmp, sf)
        return True
    except Exception:
        return False

def drop_skill_marker():
    state = load_state()
    state["skill_marker_at"] = time.time()
    return save_state(state)

def has_valid_skill_marker():
    sf = _state_file()
    try:
        if os.path.exists(sf):
            with open(sf, encoding="utf-8") as f:
                state = json.load(f)
            ts = state.get("skill_marker_at", 0)
            return (time.time() - ts) <= SKILL_MARKER_TTL
        return False  # no marker dropped yet
    except Exception:
        return True  # fail-open on read/parse failure

def log_write(path):
    state = load_state()
    writes = state.get("writes", [])
    writes.append({"path": path, "at": time.time()})
    state["writes"] = writes[-MAX_WRITES:]
    return save_state(state)
