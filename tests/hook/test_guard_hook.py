import json, os, subprocess, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
import tests.helpers as h

W = {"tool_name": "Write", "tool_input": {"file_path": "C:/vault/20-Areas/x/new.md",
    "content": "---\nokm: dated\nkind: knowledge\nvalid_until: 2026-12-01\n---\nbody"}}
E = {"tool_name": "Edit", "tool_input": {"file_path": "C:/vault/20-Areas/x/new.md",
    "old_string": "a", "new_string": "b"}}
ME = {"tool_name": "MultiEdit", "tool_input": {"edits": [
    {"file_path": "C:/vault/10-Projects/x/a.md", "old_string": "x", "new_string": "y"}]}}

class GuardHookTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._env = {"OBSIDIAN_VAULT_PATH": "C:/vault",
                     "OBSIDIAN_SUITE_STATE_DIR": self._tmp.name}

    def tearDown(self):
        self._tmp.cleanup()

    def _drop_marker(self):
        # M2: no pre-skill-marker.py hook (Task 1 spike = M1_FAIL); the writing
        # skill drops the marker by invoking hooks/lib/mark.py drop directly.
        subprocess.run([sys.executable, "hooks/lib/mark.py", "drop"],
                       capture_output=True, env=dict(os.environ, **self._env),
                       cwd=h.PLUGIN_ROOT)

    def test_write_without_marker_denied(self):
        r = h.run_hook("pre-write-guard.py", W, self._env)
        self.assertEqual(h.decision(r), "deny")

    def test_write_after_skill_allowed(self):
        self._drop_marker()
        r = h.run_hook("pre-write-guard.py", W, self._env)
        self.assertEqual(h.decision(r), "allow")

    def test_edit_without_marker_denied(self):
        r = h.run_hook("pre-write-guard.py", E, self._env)
        self.assertEqual(h.decision(r), "deny")

    def test_multiedit_without_marker_denied(self):
        r = h.run_hook("pre-write-guard.py", ME, self._env)
        self.assertEqual(h.decision(r), "deny")

    def test_non_vault_allowed(self):
        payload = {"tool_name": "Write", "tool_input": {"file_path": "C:/other/x.md", "content": "no okm"}}
        r = h.run_hook("pre-write-guard.py", payload, self._env)
        self.assertEqual(h.decision(r), "allow")

    def test_bypass_env_allowed(self):
        env = dict(self._env); env["OBSIDIAN_BYPASS_SKILL"] = "1"
        r = h.run_hook("pre-write-guard.py", W, env)
        self.assertEqual(h.decision(r), "allow")

    def test_marker_after_skill_writes_logged(self):
        self._drop_marker()
        h.run_hook("pre-write-guard.py", W, self._env)
        state_file = os.path.join(self._tmp.name, os.listdir(self._tmp.name)[0])
        with open(state_file, encoding="utf-8") as f:
            self.assertIn("C:/vault/20-Areas/x/new.md", f.read())

if __name__ == "__main__":
    unittest.main()
