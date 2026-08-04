import json
import os
import hashlib
import tempfile
import unittest

import tests.helpers as h


class RecallHooksTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = os.path.join(self._tmp.name, "vault")
        self.state = os.path.join(self._tmp.name, "state")
        os.makedirs(self.vault, exist_ok=True)
        self.env = {
            "OBSIDIAN_VAULT_PATH": self.vault,
            "OBSIDIAN_SUITE_STATE_DIR": self.state,
        }
        self._write(
            "20-Areas/source.md",
            "---\nokm: dated\ntitle: Source Decision\ncreated: 2026-08-03\n"
            "tags: [source, decision, test]\nstatus: active\nkind: decision\n"
            "valid_until: 2026-08-06\nowner: alpha\n"
            "conflicts_with: [[20-Areas/target]]\n---\n# Source\nDecision.\n",
        )
        self._write(
            "20-Areas/target.md",
            "---\nokm: timeless\ntitle: Target Note\ncreated: 2026-08-03\n"
            "tags: [target, knowledge, test]\nstatus: active\nkind: knowledge\n"
            "owner: alpha\n---\n# Target\n",
        )

    def tearDown(self):
        self._tmp.cleanup()

    def _write(self, relative, content):
        path = os.path.join(self.vault, *relative.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(content)
        return path

    def _state(self):
        names = [name for name in os.listdir(self.state) if name.startswith("state-")]
        self.assertEqual(len(names), 1)
        with open(os.path.join(self.state, names[0]), encoding="utf-8") as handle:
            return json.load(handle)

    def test_prompt_recall_adds_query_quadrant_and_index_hint(self):
        result = h.run_hook(
            "prompt-intent.py",
            {"prompt": "找一下之前的决定", "context": {"owner": "alpha"}},
            self.env,
        )
        self.assertEqual(result.returncode, 0)
        payload = json.loads(result.stdout)
        output = payload["hookSpecificOutput"]
        self.assertIn("additionalContext", output)
        self.assertRegex(output["additionalContext"], r"INDEX|MOC")
        self.assertEqual(payload["obsidian_suite"]["intent"], "recall")
        self.assertEqual(payload["obsidian_suite"]["query"]["owner"], "alpha")
        self.assertEqual(payload["obsidian_suite"]["quadrant"], "我的未知")
        self.assertEqual(payload["obsidian_suite"]["query"]["quadrant"], "我的未知")
        self.assertEqual(payload["prompt"], "找一下之前的决定")
        self.assertIn("找一下之前的决定", result.stdout)

    def test_prompt_ordinary_and_non_vault_post_write_are_noops(self):
        ordinary = {"prompt": "帮我写代码"}
        result = h.run_hook("prompt-intent.py", ordinary, self.env)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout), ordinary)
        self.assertIn("帮我写代码", result.stdout)
        post = h.run_hook(
            "post-write-processor.py",
            {
                "tool_name": "Write",
                "tool_input": {"file_path": "C:/other/note.md", "content": "x"},
            },
            self.env,
        )
        self.assertEqual(post.returncode, 0)
        self.assertEqual(json.loads(post.stdout)["tool_input"]["file_path"], "C:/other/note.md")
        self.assertFalse(os.path.exists(self.state))

    def test_post_write_records_maintenance_metrics_without_writing(self):
        source = os.path.join(self.vault, "20-Areas/source.md")
        before = self._tree_digest()
        result = h.run_hook(
            "post-write-processor.py",
            {
                "tool_name": "Write",
                "tool_input": {"file_path": source},
            },
            self.env,
        )
        self.assertEqual(result.returncode, 0)
        self.assertEqual(before, self._tree_digest())
        event = self._state()["events"][-1]
        self.assertEqual(event["event"], "governance_post_write")
        maintenance = event["maintenance"]
        self.assertIn("link_suggestion_count", maintenance)
        self.assertIn("freshness_status", maintenance)
        self.assertIn("conflict_count", maintenance)
        self.assertRegex(maintenance["snapshot_digest"], r"^[0-9a-f]{64}$")
        self.assertTrue(maintenance["maintenance_digest"]["read_only"])
        self.assertLessEqual(len(maintenance["maintenance_digest"]["items"]), 10)

    def test_stop_reports_recall_maintenance_metrics_without_mutating_state(self):
        source = os.path.join(self.vault, "20-Areas/source.md")
        warmup = h.run_hook(
            "post-write-processor.py",
            {"tool_name": "Write", "tool_input": {"file_path": source}},
            self.env,
        )
        self.assertEqual(warmup.returncode, 0)
        names = [name for name in os.listdir(self.state) if name.startswith("state-")]
        state_path = os.path.join(self.state, names[0])
        with open(state_path, "rb") as handle:
            before = hashlib.sha256(handle.read()).hexdigest()
        result = h.run_hook("stop-report.py", {"hook_event_name": "Stop"}, self.env)
        self.assertEqual(result.returncode, 0)
        with open(state_path, "rb") as handle:
            after = hashlib.sha256(handle.read()).hexdigest()
        self.assertEqual(before, after)
        summaries = [json.loads(line) for line in result.stderr.splitlines() if line.startswith("{")]
        self.assertTrue(summaries)
        summary = summaries[-1]
        for key in (
            "canonical_recall_coverage",
            "stale_notes",
            "orphan_links",
            "conflict_pairs",
            "unapplied_advisory_plans",
            "maintenance_digest",
            "snapshot",
        ):
            self.assertIn(key, summary)
        self.assertIn(summary["snapshot"]["status"], {"complete", "partial"})
        self.assertGreaterEqual(summary["snapshot"]["files_scanned"], 1)
        self.assertGreaterEqual(summary["snapshot"]["bytes_read"], 0)
        self.assertGreaterEqual(summary["snapshot"]["elapsed_ms"], 0)
        self.assertIn("canonical_recall_coverage", result.stderr)
        self.assertTrue(summary["maintenance_digest"]["read_only"])

    def _tree_digest(self):
        digest = hashlib.sha256()
        for root, _, files in os.walk(self.vault):
            for name in sorted(files):
                path = os.path.join(root, name)
                digest.update(os.path.relpath(path, self.vault).encode("utf-8"))
                with open(path, "rb") as handle:
                    digest.update(handle.read())
        return digest.hexdigest()


if __name__ == "__main__":
    unittest.main()
