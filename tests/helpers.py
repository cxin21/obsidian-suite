import json, os, subprocess, sys

PLUGIN_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

def run_hook(script_name, payload, env_extra=None):
    env = dict(os.environ)
    env["CLAUDE_PLUGIN_ROOT"] = PLUGIN_ROOT
    if env_extra:
        env.update(env_extra)
    script = os.path.join(PLUGIN_ROOT, "hooks", script_name)
    r = subprocess.run([sys.executable, script], input=json.dumps(payload),
                       capture_output=True, text=True, env=env)
    return r

def decision(r):
    try:
        return json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"]
    except Exception:
        return "allow"
