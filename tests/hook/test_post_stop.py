import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
import tests.helpers as h

class PostStopTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._env = {"OBSIDIAN_VAULT_PATH": "C:/vault", "OBSIDIAN_SUITE_STATE_DIR": self._tmp.name}

    def tearDown(self):
        self._tmp.cleanup()

    def test_post_write_logs_vault_write(self):
        h.run_hook("post-write-processor.py", {"tool_name": "Write",
            "tool_input": {"file_path": "C:/vault/10-Projects/x/a.md"}}, self._env)
        files = os.listdir(self._tmp.name)
        self.assertEqual(len(files), 1)
        self.assertIn("a.md", open(os.path.join(self._tmp.name, files[0]), encoding="utf-8").read())

    def test_post_write_inbox_hint(self):
        r = h.run_hook("post-write-processor.py", {"tool_name": "Write",
            "tool_input": {"file_path": "C:/vault/00-Inbox/unprocessed/x.md"}}, self._env)
        self.assertIn("lifecycle", r.stderr)

    def test_post_write_non_vault_noop(self):
        h.run_hook("post-write-processor.py", {"tool_name": "Write",
            "tool_input": {"file_path": "C:/other/x.md"}}, self._env)
        self.assertEqual(os.listdir(self._tmp.name), [])

    def test_stop_report_prints_writes(self):
        h.run_hook("post-write-processor.py", {"tool_name": "Write",
            "tool_input": {"file_path": "C:/vault/10-Projects/x/a.md"}}, self._env)
        r = h.run_hook("stop-report.py", {}, self._env)
        self.assertIn("1 个 vault 笔记", r.stderr)

    def test_stop_report_empty(self):
        r = h.run_hook("stop-report.py", {}, self._env)
        self.assertEqual(r.stderr, "")

if __name__ == "__main__":
    unittest.main()
