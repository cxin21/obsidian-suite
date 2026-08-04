import os
import sys
import tempfile
import unittest


ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "hooks", "lib"))
sys.path.insert(0, ROOT)

import context
from tests.helpers import governed_note


class ContextTest(unittest.TestCase):
    def test_normalize_quadrant_rejects_unknown_values(self):
        with self.assertRaises(ValueError):
            context.normalize_quadrant("自由发挥")

    def test_classify_quadrant_requires_no_question_when_context_is_complete(self):
        value = context.classify_quadrant(
            {
                "target": "alpha",
                "background": "known",
                "deliverable": "answer",
                "boundary": "read-only",
            },
            [],
        )
        self.assertEqual(value, "共同已知")

    def test_legacy_labels_are_normalized(self):
        self.assertEqual(context.normalize_quadrant("未知未知"), "共同未知")
        self.assertEqual(context.normalize_quadrant("你的已知、我的未知"), "我的未知")

    def test_classify_quadrant_priority_table(self):
        cases = [
            {
                "name": "explicit canonical quadrant overrides other fields",
                "context": {
                    "quadrant": "共同已知",
                    "experiment": "try-a",
                    "hypothesis": "maybe-b",
                },
                "missing_context": ["owner"],
                "expected": "共同已知",
            },
            {
                "name": "explicit legacy quadrant is normalized",
                "context": {
                    "quadrant": "你的已知、我的未知",
                    "target": "alpha",
                    "background": "known",
                    "deliverable": "answer",
                    "boundary": "read-only",
                },
                "missing_context": [],
                "expected": "我的未知",
            },
            {
                "name": "missing context wins over experiment and hypothesis",
                "context": {
                    "experiment": "run-sample",
                    "hypothesis": "it-might-help",
                },
                "missing_context": ["owner"],
                "expected": "我的未知",
            },
            {
                "name": "experiment or hypothesis alone returns your unknown",
                "context": {
                    "hypothesis": "maybe-this-route",
                },
                "missing_context": [],
                "expected": "你的未知",
            },
            {
                "name": "all fields missing returns shared unknown",
                "context": {},
                "missing_context": [],
                "expected": "共同未知",
            },
        ]
        for case in cases:
            with self.subTest(case=case["name"]):
                self.assertEqual(
                    context.classify_quadrant(case["context"], case["missing_context"]),
                    case["expected"],
                )

    def test_classify_quadrant_rejects_explicit_unknown_quadrant(self):
        with self.assertRaises(ValueError):
            context.classify_quadrant({"quadrant": "自由发挥"}, [])

    def test_governed_note_uses_deterministic_defaults_and_overrides(self):
        note = governed_note(owner="alpha", kind="decision", valid_until="2026-08-31")
        self.assertEqual(
            note,
            "---\n"
            "okm: timeless\n"
            "title: Example Note\n"
            "created: 2026-08-04\n"
            "tags: [one, two, three]\n"
            "status: active\n"
            "kind: decision\n"
            "owner: alpha\n"
            "valid_until: 2026-08-31\n"
            "---\n"
            "# Example\n",
        )

    def test_governed_note_never_writes_to_the_configured_vault(self):
        with tempfile.TemporaryDirectory() as vault_root:
            previous = os.environ.get("OBSIDIAN_VAULT_PATH")
            os.environ["OBSIDIAN_VAULT_PATH"] = vault_root
            try:
                note = governed_note()
                self.assertEqual(os.listdir(vault_root), [])
                self.assertIn("# Example", note)
            finally:
                if previous is None:
                    os.environ.pop("OBSIDIAN_VAULT_PATH", None)
                else:
                    os.environ["OBSIDIAN_VAULT_PATH"] = previous


if __name__ == "__main__":
    unittest.main()
