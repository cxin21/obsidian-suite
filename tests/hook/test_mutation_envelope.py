import hashlib
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace


ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "hooks", "lib"))

from event_adapter import normalize_tool_event


class MutationEnvelopeHookTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = os.path.join(self._tmp.name, "vault")
        os.makedirs(self.vault)
        def is_vault_path(path):
            try:
                return os.path.commonpath(
                    (os.path.abspath(self.vault), os.path.abspath(path))
                ) == os.path.abspath(self.vault)
            except ValueError:
                return False
        self.context = SimpleNamespace(
            vault_id="hook-vault",
            root_abs=self.vault,
            root_canonical=os.path.realpath(self.vault),
            is_vault_path=is_vault_path,
        )

    def tearDown(self):
        self._tmp.cleanup()

    def test_write_edit_and_multiedit_have_common_batch_event_contract(self):
        target = os.path.join(self.vault, "note.md")
        with open(target, "w", encoding="utf-8") as handle:
            handle.write("one two")
        events = [
            {
                "event_id": "event-write",
                "batch_id": "batch-write",
                "tool_name": "Write",
                "tool_input": {"file_path": target, "content": "new"},
            },
            {
                "event_id": "event-edit",
                "batch_id": "batch-edit",
                "tool_name": "Edit",
                "tool_input": {"file_path": target, "old_string": "one", "new_string": "1"},
            },
            {
                "event_id": "event-multiedit",
                "batch_id": "batch-multiedit",
                "tool_name": "MultiEdit",
                "tool_input": {
                    "edits": [
                        {"file_path": target, "old_string": "one", "new_string": "1"},
                        {"file_path": target, "old_string": "two", "new_string": "2"},
                    ]
                },
            },
        ]

        envelopes = [
            normalize_tool_event(event, vault_context=self.context)
            for event in events
        ]

        for envelope, event in zip(envelopes, events):
            self.assertEqual(envelope.event_id, event["event_id"])
            self.assertEqual(envelope.batch_id, event["batch_id"])
            self.assertEqual(envelope.vault_id, "hook-vault")
            self.assertFalse(envelope.mixed_scope)
            self.assertTrue(envelope.mutations)
            for mutation in envelope.mutations:
                self.assertEqual(mutation.scope, "governed")
                self.assertEqual(mutation.target_rel, "note.md")
                self.assertEqual(mutation.operation, "edit")
                self.assertEqual(len(mutation.pre_sha256), 64)
                self.assertEqual(len(mutation.proposed_sha256), 64)

        self.assertEqual(envelopes[0].tool_name, "Write")
        self.assertEqual(envelopes[1].tool_name, "Edit")
        self.assertEqual(envelopes[2].tool_name, "MultiEdit")
        self.assertEqual(
            envelopes[2].mutations[0].proposed_sha256,
            hashlib.sha256("1 2".encode("utf-8")).hexdigest(),
        )

    def test_missing_multiedit_target_is_not_authorized_as_empty_content(self):
        existing = os.path.join(self.vault, "existing.md")
        missing = os.path.join(self.vault, "missing.md")
        with open(existing, "w", encoding="utf-8") as handle:
            handle.write("actual")

        with self.assertRaisesRegex(ValueError, "^target_read_failed$"):
            normalize_tool_event(
                {
                    "tool_name": "MultiEdit",
                    "tool_input": {
                        "edits": [
                            {"file_path": existing, "old_string": "actual", "new_string": "changed"},
                            {"file_path": missing, "old_string": "missing", "new_string": "changed"},
                        ]
                    },
                },
                vault_context=self.context,
            )

    def test_valid_and_missing_targets_fail_the_whole_batch(self):
        existing = os.path.join(self.vault, "existing.md")
        missing = os.path.join(self.vault, "missing.md")
        with open(existing, "w", encoding="utf-8") as handle:
            handle.write("one")

        with self.assertRaisesRegex(ValueError, "^target_read_failed$"):
            normalize_tool_event(
                {
                    "event_id": "event-partial",
                    "batch_id": "batch-partial",
                    "tool_name": "MultiEdit",
                    "tool_input": {
                        "edits": [
                            {"file_path": existing, "old_string": "one", "new_string": "two"},
                            {"file_path": missing, "old_string": "missing", "new_string": "created"},
                        ]
                    },
                },
                vault_context=self.context,
            )
        self.assertFalse(os.path.exists(missing))


if __name__ == "__main__":
    unittest.main()
