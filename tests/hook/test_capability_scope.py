import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "hooks", "lib"))
import policy
import transaction
import tests.helpers as h


FORGED_MANIFEST_ID = "a" * 64
CONTENT = "---\nokm: dated\ntitle: Capability Note\ncreated: 2026-08-03\ntags: [capability, hook, test]\nstatus: active\nkind: knowledge\nvalid_until: 2026-12-01\n---\nbody"


class CapabilityScopeHookTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = self._tmp.name
        self.vault = os.path.join(self.base, "vault")
        self.state_dir = os.path.join(self.base, "state")
        os.makedirs(os.path.join(self.vault, "00-Inbox", "unprocessed"))
        os.makedirs(os.path.join(self.vault, "20-Areas"))
        os.makedirs(os.path.join(self.vault, "docs"))
        for source in ("FILE-ROUTING-GUIDE.md", "FILE-CONTENT-SPEC.md"):
            with open(
                os.path.join(self.vault, "docs", source),
                "w",
                encoding="utf-8",
            ) as handle:
                handle.write("<!-- governance-metadata policy_version: 1 -->\n")
        self.inbox_target = self._path("00-Inbox/unprocessed/capture.md")
        self.formal_target = self._path("20-Areas/topic/topic.md")
        self._env = {
            "OBSIDIAN_VAULT_PATH": self.vault,
            "OBSIDIAN_SUITE_STATE_DIR": self.state_dir,
        }

    def tearDown(self):
        self._tmp.cleanup()

    def _path(self, relative):
        return os.path.join(self.vault, *relative.split("/"))

    def _run_mark(self, arguments):
        return subprocess.run(
            [sys.executable, "hooks/lib/mark.py", *arguments],
            capture_output=True,
            text=True,
            env=dict(os.environ, **self._env),
            cwd=h.PLUGIN_ROOT,
        )

    def _mark(self, capability, manifest=None, targets=()):
        arguments = ["drop", "--capability", capability]
        if manifest:
            arguments.extend(["--manifest", manifest])
        for target in targets:
            arguments.extend(["--target", target])
        return self._run_mark(arguments)

    def _accept_create(self, capability, relative):
        policy_version = policy.load_policy(self.vault)["policy_version"]
        manifest = transaction.build_manifest(
            self.vault,
            [
                {
                    "operation_id": capability + "-create",
                    "type": "create",
                    "source": None,
                    "target": relative,
                    "content": CONTENT,
                }
            ],
            policy_version,
            "shared_known",
            1.0,
        )
        manifest_path = os.path.join(self.base, capability + "-manifest.json")
        with open(manifest_path, "w", encoding="utf-8") as handle:
            json.dump(manifest, handle)
        result = self._run_mark(
            [
                "accept",
                "--capability",
                capability,
                "--manifest-file",
                manifest_path,
            ]
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return manifest

    def _write(self, target, capability=None):
        tool_input = {"file_path": target, "content": CONTENT}
        if capability:
            tool_input["capability"] = capability
        return h.run_hook(
            "pre-write-guard.py",
            {"tool_name": "Write", "tool_input": tool_input},
            self._env,
        )

    def test_writing_create_in_inbox_is_allowed_once(self):
        self.assertEqual(self._mark("writing").returncode, 0)

        self.assertEqual(h.decision(self._write(self.inbox_target)), "allow")
        self.assertEqual(h.decision(self._write(self.inbox_target)), "deny")

    def test_writing_edit_is_denied(self):
        self.assertEqual(self._mark("writing").returncode, 0)
        payload = {
            "tool_name": "Edit",
            "tool_input": {
                "file_path": self.inbox_target,
                "old_string": "a",
                "new_string": "b",
            },
        }

        self.assertEqual(h.decision(h.run_hook("pre-write-guard.py", payload, self._env)), "deny")

    def test_lifecycle_without_manifest_is_denied(self):
        self.assertNotEqual(
            self._mark("lifecycle", targets=[self.formal_target]).returncode, 0
        )
        self.assertEqual(h.decision(self._write(self.formal_target, "lifecycle")), "deny")

    def test_unaccepted_valid_manifest_id_is_denied(self):
        result = self._mark(
            "lifecycle", FORGED_MANIFEST_ID, [self.formal_target]
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(h.decision(self._write(self.formal_target, "lifecycle")), "deny")

    def test_manifest_cli_without_targets_requires_accepted_record(self):
        self.assertNotEqual(
            self._mark("lifecycle", FORGED_MANIFEST_ID).returncode,
            0,
        )

        self.assertEqual(h.decision(self._write(self.formal_target, "lifecycle")), "deny")

    def test_accepted_lifecycle_target_is_allowed(self):
        manifest = self._accept_create("lifecycle", "20-Areas/topic/topic.md")
        self.assertEqual(
            self._mark("lifecycle", manifest["manifest_id"]).returncode,
            0,
        )

        self.assertEqual(h.decision(self._write(self.formal_target, "lifecycle")), "allow")

    def test_link_capability_does_not_authorize_other_target(self):
        manifest = self._accept_create("link", "index.md")
        self.assertEqual(self._mark("link", manifest["manifest_id"]).returncode, 0)

        self.assertEqual(
            h.decision(self._write(self.formal_target, "link")),
            "deny",
        )

    def test_rollback_capability_does_not_authorize_other_target(self):
        manifest = self._accept_create("rollback", "restored.md")
        self.assertEqual(self._mark("rollback", manifest["manifest_id"]).returncode, 0)

        self.assertEqual(
            h.decision(self._write(self._path("20-Areas/not-in-manifest.md"), "rollback")),
            "deny",
        )

    def test_capability_dropped_for_another_vault_is_denied(self):
        self.assertEqual(self._mark("writing").returncode, 0)
        other_vault = os.path.join(self.base, "other-vault")
        os.makedirs(os.path.join(other_vault, "00-Inbox", "unprocessed"))
        other_env = dict(self._env)
        other_env["OBSIDIAN_VAULT_PATH"] = other_vault
        payload = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": os.path.join(
                    other_vault, "00-Inbox", "unprocessed", "new.md"
                ),
                "content": CONTENT,
            },
        }

        self.assertEqual(
            h.decision(h.run_hook("pre-write-guard.py", payload, other_env)),
            "deny",
        )

    def test_bypass_records_reason_target_and_actor(self):
        env = dict(self._env)
        env.update(
            {
                "OBSIDIAN_BYPASS_SKILL": "1",
                "OBSIDIAN_BYPASS_REASON": "emergency repair",
                "OBSIDIAN_BYPASS_ACTOR": "operator",
            }
        )

        result = h.run_hook(
            "pre-write-guard.py",
            {
                "tool_name": "Edit",
                "tool_input": {
                    "file_path": self.formal_target,
                    "old_string": "a",
                    "new_string": "b",
                },
            },
            env,
        )

        self.assertEqual(h.decision(result), "allow")
        state_files = [name for name in os.listdir(self.state_dir) if name.startswith("state-")]
        self.assertEqual(len(state_files), 1)
        with open(os.path.join(self.state_dir, state_files[0]), encoding="utf-8") as handle:
            event = json.load(handle)["events"][-1]
        self.assertEqual(
            {key: event[key] for key in ("event", "reason", "target", "actor")},
            {
                "event": "bypass",
                "reason": "emergency repair",
                "target": self.formal_target,
                "actor": "operator",
            },
        )

    def test_bypass_is_denied_when_event_log_is_unavailable(self):
        blocked_state_dir = os.path.join(self.base, "not-a-directory")
        with open(blocked_state_dir, "w", encoding="utf-8") as handle:
            handle.write("blocked")
        env = dict(self._env)
        env.update(
            {
                "OBSIDIAN_SUITE_STATE_DIR": blocked_state_dir,
                "OBSIDIAN_BYPASS_SKILL": "1",
            }
        )

        result = h.run_hook(
            "pre-write-guard.py",
            {
                "tool_name": "Edit",
                "tool_input": {
                    "file_path": self.formal_target,
                    "old_string": "a",
                    "new_string": "b",
                },
            },
            env,
        )

        self.assertEqual(h.decision(result), "deny")


if __name__ == "__main__":
    unittest.main()
