import json, glob, os, subprocess, sys, tempfile, unittest

PLUGIN_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

class MarkHookTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._env = dict(os.environ)
        self._env["OBSIDIAN_SUITE_STATE_DIR"] = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def _marker_present(self):
        for f in glob.glob(os.path.join(self._tmp.name, "*.json")):
            d = json.load(open(f, encoding="utf-8"))
            if d.get("skill_marker_at", 0) > 0:
                return True
        return False

    def test_writing_skill_drops_marker(self):
        # M1 (confirmed): PreToolUse:Skill fires → pre-skill-marker.py drops marker
        import tests.helpers as h
        h.run_hook("pre-skill-marker.py", {"tool_name": "Skill", "tool_input": {"skill": "obsidian-suite:writing"}}, self._env)
        self.assertTrue(self._marker_present())

    def test_other_skill_no_marker(self):
        import tests.helpers as h
        h.run_hook("pre-skill-marker.py", {"tool_name": "Skill", "tool_input": {"skill": "obsidian-suite:lifecycle"}}, self._env)
        self.assertFalse(self._marker_present())

    def test_mark_drop_fallback(self):
        # mark.py 保留作手动兜底
        r = subprocess.run([sys.executable, "hooks/lib/mark.py", "drop"],
                           capture_output=True, text=True, env=self._env, cwd=PLUGIN_ROOT)
        self.assertEqual(r.returncode, 0)
        self.assertTrue(self._marker_present())

    def test_mark_status_no_marker(self):
        r = subprocess.run([sys.executable, "hooks/lib/mark.py", "status"],
                           capture_output=True, text=True, env=self._env, cwd=PLUGIN_ROOT)
        self.assertEqual(r.returncode, 0)
        self.assertIn("marker valid: no", r.stdout)

    def test_prompt_intent_hits(self):
        import tests.helpers as h
        r = h.run_hook("prompt-intent.py", {"prompt": "记一下这个想法"}, self._env)
        out = json.loads(r.stdout)
        self.assertIn("additionalContext", out["hookSpecificOutput"])

    def test_prompt_intent_miss(self):
        import tests.helpers as h
        r = h.run_hook("prompt-intent.py", {"prompt": "帮我写代码"}, self._env)
        out = json.loads(r.stdout)
        self.assertNotIn("hookSpecificOutput", out)

if __name__ == "__main__":
    unittest.main()
