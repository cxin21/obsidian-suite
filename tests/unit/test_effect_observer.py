import hashlib
import os
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "hooks", "lib"))

import effect_observer


class EffectObserverTest(unittest.TestCase):
    def test_matching_post_image_is_observed(self):
        with tempfile.TemporaryDirectory() as directory:
            target = os.path.join(directory, "note.md")
            with open(target, "w", encoding="utf-8") as handle:
                handle.write("new")
            digest = hashlib.sha256(b"new").hexdigest()
            event, unknowns = effect_observer.observe_tool_effect(
                {
                    "tool_name": "Edit",
                    "tool_input": {"file_path": target},
                    "batch_id": "batch-observed",
                },
                expected_event={
                    "event_id": "pre-event",
                    "batch_id": "batch-observed",
                    "mutations": [{"target_abs": target, "proposed_sha256": digest}],
                },
            )

        self.assertEqual(event["mutations"][0]["status"], "observed")
        self.assertEqual(unknowns, [])

    def test_changed_post_image_is_drift_not_success(self):
        with tempfile.TemporaryDirectory() as directory:
            target = os.path.join(directory, "note.md")
            with open(target, "w", encoding="utf-8") as handle:
                handle.write("actual")
            event, unknowns = effect_observer.observe_tool_effect(
                {
                    "tool_name": "Write",
                    "tool_input": {"file_path": target},
                    "batch_id": "batch-drift",
                },
                expected_event={
                    "batch_id": "batch-drift",
                    "mutations": [{"target_abs": target, "proposed_sha256": "0" * 64}],
                },
            )

        self.assertEqual(event["mutations"][0]["status"], "effect_drift")
        self.assertEqual(unknowns, [])


if __name__ == "__main__":
    unittest.main()
