import json
import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
import tests.helpers as h


class PostStopTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = os.path.join(self._tmp.name, "vault")
        os.makedirs(os.path.join(self.vault, ".obsidian"))
        self.state = os.path.join(self._tmp.name, "state")
        self.vault_display = self.vault.replace("\\", "/")
        self._env = {"OBSIDIAN_VAULT_PATH": self.vault_display, "OBSIDIAN_SUITE_STATE_DIR": self.state}

    def tearDown(self):
        self._tmp.cleanup()

    def _path(self, relative):
        return self.vault_display + "/" + relative

    def test_post_write_logs_vault_write(self):
        r = h.run_hook("post-write-processor.py", {"tool_name": "Write",
            "tool_input": {"file_path": self._path("10-Projects/x/a.md")}}, self._env)
        self.assertEqual(r.returncode, 0)
        files = os.listdir(self.state)
        self.assertEqual(len(files), 1)
        with open(os.path.join(self.state, files[0]), encoding="utf-8") as handle:
            self.assertIn("a.md", handle.read())

    def test_post_write_inbox_hint(self):
        r = h.run_hook("post-write-processor.py", {"tool_name": "Write",
            "tool_input": {"file_path": self._path("00-Inbox/unprocessed/x.md")}}, self._env)
        self.assertEqual(r.returncode, 0)
        self.assertIn("lifecycle", r.stderr)

    def test_post_edit_and_multiedit_emit_per_target_observations(self):
        edit_target = self._path("10-Projects/edit.md")
        multi_target = self._path("10-Projects/multi.md")
        os.makedirs(os.path.dirname(edit_target))
        with open(edit_target, "w", encoding="utf-8") as handle:
            handle.write("old")
        with open(multi_target, "w", encoding="utf-8") as handle:
            handle.write("one two")

        edit = h.run_hook(
            "post-write-processor.py",
            {
                "event_id": "post-edit-event",
                "batch_id": "post-edit-batch",
                "tool_name": "Edit",
                "tool_input": {
                    "file_path": edit_target,
                    "old_string": "old",
                    "new_string": "new",
                },
            },
            self._env,
        )
        multi = h.run_hook(
            "post-write-processor.py",
            {
                "event_id": "post-multi-event",
                "batch_id": "post-multi-batch",
                "tool_name": "MultiEdit",
                "tool_input": {
                    "edits": [
                        {"file_path": multi_target, "old_string": "one", "new_string": "1"},
                        {"file_path": multi_target, "old_string": "two", "new_string": "2"},
                    ]
                },
            },
            self._env,
        )

        self.assertEqual(edit.returncode, 0)
        self.assertEqual(multi.returncode, 0)
        state_files = [name for name in os.listdir(self.state) if name.startswith("state-")]
        self.assertEqual(len(state_files), 1)
        with open(os.path.join(self.state, state_files[0]), encoding="utf-8") as handle:
            events = json.load(handle)["events"]
        observations = [event for event in events if event.get("event") == "governance_post_observation"]
        self.assertEqual({event["batch_id"] for event in observations}, {"post-edit-batch", "post-multi-batch"})
        self.assertTrue(all(event["mutations"] for event in observations))
        self.assertEqual(
            sum(len(event["mutations"]) for event in observations),
            3,
        )

    def test_post_observation_marks_missing_effect_as_unknown(self):
        target = self._path("10-Projects/missing.md")
        result = h.run_hook(
            "post-write-processor.py",
            {
                "event_id": "unknown-event",
                "batch_id": "unknown-batch",
                "tool_name": "Edit",
                "tool_input": {
                    "file_path": target,
                    "old_string": "old",
                    "new_string": "new",
                },
            },
            self._env,
        )

        self.assertEqual(result.returncode, 0)
        state_files = [name for name in os.listdir(self.state) if name.startswith("state-")]
        with open(os.path.join(self.state, state_files[0]), encoding="utf-8") as handle:
            events = json.load(handle)["events"]
        self.assertEqual(events[-1]["event"], "effect_unknown")
        self.assertEqual(events[-1]["batch_id"], "unknown-batch")

    def test_post_write_non_vault_noop(self):
        r = h.run_hook("post-write-processor.py", {"tool_name": "Write",
            "tool_input": {"file_path": "C:/other/x.md"}}, self._env)
        self.assertEqual(r.returncode, 0)
        self.assertFalse(os.path.exists(self.state))

    def test_stop_report_prints_writes(self):
        post = h.run_hook("post-write-processor.py", {"tool_name": "Write",
            "tool_input": {"file_path": self._path("10-Projects/x/a.md")}}, self._env)
        self.assertEqual(post.returncode, 0)
        r = h.run_hook("stop-report.py", {}, self._env)
        self.assertEqual(r.returncode, 0)
        self.assertIn("本会话写入 1 个 vault 笔记", r.stderr)
        self.assertIn(self._path("10-Projects/x/a.md"), r.stderr)

    def test_stop_report_empty(self):
        r = h.run_hook("stop-report.py", {}, self._env)
        self.assertEqual(r.returncode, 0)
        self.assertIn("maintenance_digest", r.stderr)
        self.assertIn('"applied_manifests": 0', r.stderr)


if __name__ == "__main__":
    unittest.main()
