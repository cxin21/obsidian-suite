import json
import os
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "hooks", "lib"))

from event_adapter import normalize_tool_event
import tests.helpers as h


class BatchAuthorizationTest(unittest.TestCase):
    def test_post_tool_use_covers_all_mutating_tool_shapes(self):
        with open(os.path.join(ROOT, "hooks", "hooks.json"), encoding="utf-8") as handle:
            configuration = json.load(handle)
        entries = configuration["hooks"]["PostToolUse"]
        matchers = {entry.get("matcher") for entry in entries}
        self.assertIn("Write|Edit|MultiEdit", matchers)

    def test_mixed_scope_is_a_single_denial_boundary(self):
        with tempfile.TemporaryDirectory() as directory:
            vault = os.path.join(directory, "vault")
            external = os.path.join(directory, "external")
            os.makedirs(vault)
            os.makedirs(external)
            inside = os.path.join(vault, "inside.md")
            outside = os.path.join(external, "outside.md")
            for path, content in ((inside, "inside"), (outside, "outside")):
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write(content)

            def is_vault_path(path):
                return os.path.commonpath((os.path.abspath(vault), os.path.abspath(path))) == os.path.abspath(vault)

            context = SimpleNamespace(
                vault_id="batch-vault",
                root_abs=vault,
                root_canonical=os.path.realpath(vault),
                is_vault_path=is_vault_path,
            )
            envelope = normalize_tool_event(
                {
                    "event_id": "event-mixed",
                    "batch_id": "batch-mixed",
                    "tool_name": "MultiEdit",
                    "tool_input": {
                        "edits": [
                            {"file_path": inside, "old_string": "inside", "new_string": "changed"},
                            {"file_path": outside, "old_string": "outside", "new_string": "changed"},
                        ]
                    },
                },
                vault_context=context,
            )

        self.assertTrue(envelope.mixed_scope)
        self.assertEqual(envelope.batch_id, "batch-mixed")
        self.assertEqual({item.scope for item in envelope.mutations}, {"governed", "external"})

    def test_pre_tool_use_denies_mixed_scope_before_capability_checks(self):
        with tempfile.TemporaryDirectory() as directory:
            vault = os.path.join(directory, "vault")
            external = os.path.join(directory, "external")
            state = os.path.join(directory, "state")
            os.makedirs(vault)
            os.makedirs(external)
            inside = os.path.join(vault, "inside.md")
            outside = os.path.join(external, "outside.md")
            for path, content in ((inside, "inside"), (outside, "outside")):
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write(content)
            result = h.run_hook(
                "pre-write-guard.py",
                {
                    "event_id": "runtime-mixed-event",
                    "batch_id": "runtime-mixed-batch",
                    "tool_name": "MultiEdit",
                    "tool_input": {
                        "edits": [
                            {"file_path": inside, "old_string": "inside", "new_string": "changed"},
                            {"file_path": outside, "old_string": "outside", "new_string": "changed"},
                        ]
                    },
                },
                {"OBSIDIAN_VAULT_PATH": vault, "OBSIDIAN_SUITE_STATE_DIR": state},
            )

        self.assertEqual(result.returncode, 0)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("mixed_scope_batch", payload["governance"]["reason_codes"])

    def test_allowed_batch_persists_batch_and_mutation_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            vault = os.path.join(directory, "vault")
            state = os.path.join(directory, "state")
            os.makedirs(os.path.join(vault, "00-Inbox", "unprocessed"))
            target = os.path.join(vault, "00-Inbox", "unprocessed", "capture.md")
            env = {"OBSIDIAN_VAULT_PATH": vault, "OBSIDIAN_SUITE_STATE_DIR": state}
            dropped = subprocess.run(
                [sys.executable, "hooks/lib/mark.py", "drop", "--capability", "writing", "--target", target],
                capture_output=True,
                text=True,
                env=dict(os.environ, **env),
                cwd=ROOT,
            )
            self.assertEqual(dropped.returncode, 0, dropped.stderr)
            result = h.run_hook(
                "pre-write-guard.py",
                {
                    "event_id": "runtime-allowed-event",
                    "batch_id": "runtime-allowed-batch",
                    "tool_name": "Write",
                    "tool_input": {
                        "file_path": target,
                        "content": "---\nokm: dated\ntitle: Capture\ncreated: 2026-08-04\ntags: [batch, capture, test]\nstatus: draft\nkind: knowledge\nvalid_until: 2026-12-01\n---\nbody",
                    },
                },
                env,
            )
            self.assertEqual(result.returncode, 0)
            payload = json.loads(result.stdout)
            self.assertEqual(payload["hookSpecificOutput"]["permissionDecision"], "allow", payload)
            with open(os.path.join(state, next(name for name in os.listdir(state) if name.startswith("state-"))), encoding="utf-8") as handle:
                events = json.load(handle)["events"]

        allowed = next(
            event
            for event in reversed(events)
            if event.get("event") in {"governance_allowed", "governance_warned"}
        )
        self.assertEqual(allowed["batch_id"], "runtime-allowed-batch")
        self.assertEqual(len(allowed["mutations"]), 1)
        self.assertEqual(allowed["mutations"][0]["target_abs"], os.path.abspath(target))


if __name__ == "__main__":
    unittest.main()
