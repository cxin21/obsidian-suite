import hashlib
import json
import os
import sys
import tempfile
import unittest


ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "hooks", "lib"))
sys.path.insert(0, ROOT)

import governance
import policy
import tests.helpers as h
from tests.helpers import governed_note


class CaptureReviewFlowHookTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = os.path.join(self._tmp.name, "vault")
        self.state = os.path.join(self._tmp.name, "state")
        os.makedirs(self.vault, exist_ok=True)
        self.env = {
            "OBSIDIAN_VAULT_PATH": self.vault,
            "OBSIDIAN_SUITE_STATE_DIR": self.state,
        }
        self.contract = policy.load_policy(
            os.path.join(ROOT, "docs", "vault-policy.yaml")
        )

    def tearDown(self):
        self._tmp.cleanup()

    def test_shared_known_capture_does_not_add_a_clarification_question(self):
        result = h.run_hook(
            "prompt-intent.py",
            {
                "prompt": "记录 alpha 的决定",
                "context": {
                    "target": "alpha",
                    "background": "known",
                    "deliverable": "capture",
                    "boundary": "Inbox only",
                },
            },
            self.env,
        )

        self.assertEqual(result.returncode, 0)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["obsidian_suite"]["intent"], "capture")
        self.assertEqual(payload["obsidian_suite"]["quadrant"], "共同已知")
        self.assertEqual(payload["obsidian_suite"]["missing_context"], [])
        self.assertEqual(
            payload["obsidian_suite"]["capture"],
            {"status": "pending_review"},
        )
        self.assertEqual(
            payload["obsidian_suite"]["authority"],
            {"status": "temporary", "canonical": False},
        )
        self.assertEqual(payload["obsidian_suite"]["capture_status"], "pending_review")
        self.assertEqual(payload["obsidian_suite"]["authority_status"], "temporary")
        self.assertNotIn("clarification_question", payload["obsidian_suite"])

    def test_my_unknown_capture_asks_only_for_the_owner(self):
        result = h.run_hook(
            "prompt-intent.py",
            {"prompt": "记录这个决定"},
            self.env,
        )

        self.assertEqual(result.returncode, 0)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["obsidian_suite"]["intent"], "capture")
        self.assertEqual(payload["obsidian_suite"]["quadrant"], "我的未知")
        self.assertEqual(payload["obsidian_suite"]["missing_context"], ["owner"])
        self.assertEqual(
            payload["obsidian_suite"]["capture"],
            {"status": "pending_review"},
        )
        self.assertEqual(
            payload["obsidian_suite"]["authority"],
            {"status": "temporary", "canonical": False},
        )
        self.assertEqual(payload["obsidian_suite"]["clarification_field"], "owner")
        self.assertEqual(
            payload["obsidian_suite"]["clarification_question"],
            "这条内容属于哪个 owner 或知识域？",
        )
        self.assertEqual(payload["obsidian_suite"]["review_reasons"], ["owner_ambiguous"])

    def test_incomplete_context_asks_only_the_first_result_changing_question(self):
        result = h.run_hook(
            "prompt-intent.py",
            {
                "prompt": "记录这个项目复盘",
                "context": {
                    "owner": "alpha",
                    "background": "known",
                    "deliverable": "capture",
                    "boundary": "Inbox only",
                },
            },
            self.env,
        )

        self.assertEqual(result.returncode, 0)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["obsidian_suite"]["quadrant"], "我的未知")
        self.assertEqual(payload["obsidian_suite"]["clarification_field"], "target")
        self.assertEqual(payload["obsidian_suite"]["clarification_count"], 1)
        self.assertEqual(
            payload["obsidian_suite"]["authority"],
            {"status": "temporary", "canonical": False},
        )
        self.assertNotRegex(
            payload["obsidian_suite"]["clarification_question"],
            r"tag|backlink|MOC",
        )

    def test_uncertain_capture_is_marked_noncanonical(self):
        result = governance.evaluate_note(
            "00-Inbox/unprocessed/candidate.md",
            governed_note(confidence="0.40"),
            self.contract,
            as_of="2026-08-04",
        )

        self.assertEqual(result["decision"], "review")
        self.assertEqual(result["route"]["status"], "pending_review")
        self.assertEqual(result["authority"]["status"], "temporary")
        self.assertFalse(result["authority"]["canonical"])

    def test_capture_review_flow_remains_read_only(self):
        before = self._tree_digest()

        result = h.run_hook(
            "prompt-intent.py",
            {"prompt": "记录这个决定"},
            self.env,
        )

        self.assertEqual(result.returncode, 0)
        self.assertEqual(before, self._tree_digest())
        self.assertFalse(os.path.exists(self.state))
        payload = json.loads(result.stdout)
        self.assertEqual(
            payload["obsidian_suite"]["authority"],
            {"status": "temporary", "canonical": False},
        )
        self.assertEqual(payload["obsidian_suite"]["authority_status"], "temporary")
        self.assertIn("capture_status", payload["obsidian_suite"])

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
