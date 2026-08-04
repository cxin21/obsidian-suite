import hashlib
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace


ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "hooks", "lib"))

from event_adapter import Mutation, MutationEnvelope, envelope_from_metadata, normalize_tool_event


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class EventAdapterTest(unittest.TestCase):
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
            vault_id="vault-test",
            root_abs=self.vault,
            root_canonical=os.path.realpath(self.vault),
            is_vault_path=is_vault_path,
        )

    def tearDown(self):
        self._tmp.cleanup()

    def _path(self, relative, root=None):
        return os.path.join(root or self.vault, *relative.split("/"))

    def _event(self, tool_name, tool_input):
        return {
            "event_id": "event-test",
            "batch_id": "batch-test",
            "tool_name": tool_name,
            "tool_input": tool_input,
        }

    def test_write_create_and_edit_share_mutation_shape(self):
        create_target = self._path("new.md")
        created = normalize_tool_event(
            self._event(
                "write",
                {"file_path": create_target, "content": "new content", "capability": "writing"},
            ),
            vault_context=self.context,
        )
        self.assertIsInstance(created, MutationEnvelope)
        self.assertEqual(created.tool_name, "Write")
        self.assertEqual(created.vault_id, "vault-test")
        self.assertEqual(created.mutations, (
            Mutation(
                target_abs=os.path.abspath(create_target),
                target_rel="new.md",
                operation="create",
                scope="governed",
                capability="writing",
                pre_sha256=None,
                proposed_sha256=digest("new content"),
                source_index=0,
            ),
        ))

        with open(create_target, "w", encoding="utf-8") as handle:
            handle.write("old content")
        edited = normalize_tool_event(
            self._event(
                "WRITE",
                {"file_path": create_target, "content": "replacement"},
            ),
            vault_context=self.context,
        )
        mutation = edited.mutations[0]
        self.assertEqual(edited.tool_name, "Write")
        self.assertEqual(mutation.operation, "edit")
        self.assertEqual(mutation.pre_sha256, digest("old content"))
        self.assertEqual(mutation.proposed_sha256, digest("replacement"))

    def test_edit_hashes_the_reconstructed_proposed_image(self):
        target = self._path("note.md")
        with open(target, "w", encoding="utf-8") as handle:
            handle.write("alpha beta")

        envelope = normalize_tool_event(
            self._event(
                "Edit",
                {"file_path": target, "old_string": "alpha", "new_string": "omega"},
            ),
            vault_context=self.context,
        )

        mutation = envelope.mutations[0]
        self.assertEqual(mutation.operation, "edit")
        self.assertEqual(mutation.pre_sha256, digest("alpha beta"))
        self.assertEqual(mutation.proposed_sha256, digest("omega beta"))

    def test_multiedit_groups_same_target_but_retains_source_order(self):
        target = self._path("note.md")
        with open(target, "w", encoding="utf-8") as handle:
            handle.write("a a")

        envelope = normalize_tool_event(
            self._event(
                "MultiEdit",
                {
                    "edits": [
                        {"file_path": target, "old_string": "a", "new_string": "b"},
                        {"file_path": target, "old_string": "b", "new_string": "c"},
                    ]
                },
            ),
            vault_context=self.context,
        )

        self.assertEqual(len(envelope.mutations), 2)
        self.assertEqual([item.source_index for item in envelope.mutations], [0, 1])
        self.assertEqual(
            {item.pre_sha256 for item in envelope.mutations},
            {digest("a a")},
        )
        self.assertEqual(
            {item.proposed_sha256 for item in envelope.mutations},
            {digest("c a")},
        )

    def test_mixed_governed_and_external_targets_are_flagged(self):
        governed_target = self._path("inside.md")
        external_root = os.path.join(self._tmp.name, "external")
        os.makedirs(external_root)
        external_target = self._path("outside.md", external_root)
        with open(governed_target, "w", encoding="utf-8") as handle:
            handle.write("inside")
        with open(external_target, "w", encoding="utf-8") as handle:
            handle.write("outside")

        envelope = normalize_tool_event(
            self._event(
                "MultiEdit",
                {
                    "edits": [
                        {"file_path": governed_target, "old_string": "inside", "new_string": "one"},
                        {"file_path": external_target, "old_string": "outside", "new_string": "two"},
                    ]
                },
            ),
            vault_context=self.context,
        )

        self.assertTrue(envelope.mixed_scope)
        self.assertEqual([item.scope for item in envelope.mutations], ["governed", "external"])
        self.assertEqual(envelope.mutations[1].target_rel, "")

    def test_invalid_preimage_raises_stable_reason_code(self):
        target = self._path("note.md")
        with open(target, "w", encoding="utf-8") as handle:
            handle.write("actual")

        with self.assertRaisesRegex(ValueError, "^edit_preimage_mismatch$"):
            normalize_tool_event(
                self._event(
                    "Edit",
                    {"file_path": target, "old_string": "missing", "new_string": "replacement"},
                ),
                vault_context=self.context,
            )

    def test_multiedit_groups_duplicate_targets_across_case_and_dot_segments(self):
        target = self._path("nested/note.md")
        os.makedirs(os.path.dirname(target))
        with open(target, "w", encoding="utf-8") as handle:
            handle.write("x x")

        case_variant = target.upper()
        dot_variant = os.path.join(os.path.dirname(target), "..", "nested", "note.md")
        envelope = normalize_tool_event(
            self._event(
                "MultiEdit",
                {
                    "edits": [
                        {
                            "file_path": case_variant,
                            "old_string": "x",
                            "new_string": "y",
                            "replace_all": True,
                        },
                        {
                            "file_path": dot_variant,
                            "old_string": "y",
                            "new_string": "z",
                            "replace_all": True,
                        },
                    ]
                },
            ),
            vault_context=self.context,
        )

        self.assertEqual(len(envelope.mutations), 2)
        self.assertEqual([item.source_index for item in envelope.mutations], [0, 1])
        self.assertEqual(
            {item.pre_sha256 for item in envelope.mutations},
            {digest("x x")},
        )
        self.assertEqual(
            {item.proposed_sha256 for item in envelope.mutations},
            {digest("z z")},
        )
        self.assertEqual({item.target_rel for item in envelope.mutations}, {"nested/note.md"})

    def test_empty_and_unicode_content_are_hashed_without_loss(self):
        target = self._path("unicode.md")
        content = "你好，世界 🌏\n"
        envelope = normalize_tool_event(
            self._event(
                "Write",
                {"file_path": target, "content": content},
            ),
            vault_context=self.context,
        )
        self.assertIsNone(envelope.mutations[0].pre_sha256)
        self.assertEqual(envelope.mutations[0].proposed_sha256, digest(content))

        empty_target = self._path("empty.md")
        empty = normalize_tool_event(
            self._event(
                "Write",
                {"file_path": empty_target, "content": ""},
            ),
            vault_context=self.context,
        )
        self.assertEqual(empty.mutations[0].proposed_sha256, digest(""))

    def test_external_target_is_classified_without_vault_relative_path(self):
        external_root = os.path.join(self._tmp.name, "external")
        os.makedirs(external_root)
        target = os.path.join(external_root, "outside.md")

        envelope = normalize_tool_event(
            self._event(
                "Write",
                {"file_path": target, "content": "external"},
            ),
            vault_context=self.context,
        )

        mutation = envelope.mutations[0]
        self.assertEqual(mutation.scope, "external")
        self.assertEqual(mutation.target_rel, "")
        self.assertEqual(mutation.operation, "create")

    def test_external_edit_is_normalized_without_reading_or_authorizing_it(self):
        external_root = os.path.join(self._tmp.name, "external")
        os.makedirs(external_root)
        target = os.path.join(external_root, "missing.md")

        envelope = normalize_tool_event(
            self._event(
                "Edit",
                {"file_path": target, "old_string": "old", "new_string": "new"},
            ),
            vault_context=self.context,
        )

        mutation = envelope.mutations[0]
        self.assertEqual(mutation.scope, "external")
        self.assertIsNone(mutation.pre_sha256)
        self.assertIsNone(mutation.proposed_sha256)

    def test_missing_scope_classifier_fails_closed(self):
        target = self._path("note.md")
        context = SimpleNamespace(
            vault_id="vault-test",
            root_abs=self.vault,
            root_canonical=os.path.realpath(self.vault),
        )
        with self.assertRaisesRegex(ValueError, "^vault_context_scope_unavailable$"):
            normalize_tool_event(
                self._event("Write", {"file_path": target, "content": "note"}),
                vault_context=context,
            )

    def test_missing_edit_image_has_stable_error_instead_of_empty_proposed_hash(self):
        target = self._path("note.md")
        with open(target, "w", encoding="utf-8") as handle:
            handle.write("actual")

        with self.assertRaisesRegex(ValueError, "^invalid_edit_shape$"):
            normalize_tool_event(
                self._event(
                    "Edit",
                    {"file_path": target, "old_string": "actual"},
                ),
                vault_context=self.context,
            )

    def test_persisted_envelope_can_be_rehydrated_for_post_observation(self):
        envelope = normalize_tool_event(
            self._event(
                "Write",
                {"file_path": self._path("note.md"), "content": "new"},
            ),
            vault_context=self.context,
        )
        restored = envelope_from_metadata({
            "event_id": envelope.event_id,
            "batch_id": envelope.batch_id,
            "tool_name": envelope.tool_name,
            "vault_id": envelope.vault_id,
            "mixed_scope": envelope.mixed_scope,
            "mutations": [item.__dict__ for item in envelope.mutations],
        })

        self.assertEqual(restored, envelope)


if __name__ == "__main__":
    unittest.main()
