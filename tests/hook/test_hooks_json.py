import json, os, unittest

class HooksJsonTest(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(os.path.dirname(__file__), "..", "..", "hooks", "hooks.json")
        self.cfg = json.load(open(self.path, encoding="utf-8"))

    def test_expected_hook_ids_present(self):
        ids = []
        for event, entries in self.cfg["hooks"].items():
            for e in entries:
                ids.append(e.get("id", ""))
        # M1 (confirmed 2026-08-01): PreToolUse:Skill fires; pre-skill-marker is live.
        for expected in ("obsidian-suite:pre-write-guard",
                         "obsidian-suite:pre-skill-marker",
                         "obsidian-suite:prompt-intent",
                         "obsidian-suite:post-write-processor",
                         "obsidian-suite:stop-report"):
            self.assertIn(expected, ids)

    def test_commands_point_to_existing_scripts(self):
        root = os.path.join(os.path.dirname(__file__), "..", "..")
        for event, entries in self.cfg["hooks"].items():
            for e in entries:
                for h in e.get("hooks", []):
                    cmd = h.get("command", "")
                    self.assertIn("${CLAUDE_PLUGIN_ROOT}/hooks/", cmd)
                    script = cmd.split("${CLAUDE_PLUGIN_ROOT}/")[1].split('"')[0]
                    self.assertTrue(os.path.exists(os.path.join(root, script)), script)

    def test_matchers(self):
        pretool = {e.get("id"): e.get("matcher", "") for e in self.cfg["hooks"]["PreToolUse"]}
        self.assertEqual(pretool["obsidian-suite:pre-write-guard"], "Write|Edit|MultiEdit")
        self.assertEqual(pretool["obsidian-suite:pre-skill-marker"], "Skill")

if __name__ == "__main__":
    unittest.main()
