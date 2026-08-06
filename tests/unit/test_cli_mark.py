import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "hooks", "lib"))

import policy
import state
import transaction

MARK_PY = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "hooks", "lib", "mark.py")
)


class MarkCliTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = self._tmp.name
        self.state_dir = os.path.join(self.base, "state")
        self.vault = os.path.join(self.base, "vault")
        os.makedirs(os.path.join(self.vault, "00-Inbox", "unprocessed"))
        os.makedirs(os.path.join(self.vault, "20-Areas"))
        state.set_state_dir(self.state_dir)
        self._previous_vault = os.environ.get("OBSIDIAN_VAULT_PATH")
        self._previous_policy = os.environ.get("OBSIDIAN_POLICY_PATH")
        self._previous_state_dir = os.environ.get("OBSIDIAN_SUITE_STATE_DIR")
        os.environ["OBSIDIAN_VAULT_PATH"] = self.vault
        os.environ["OBSIDIAN_SUITE_STATE_DIR"] = self.state_dir
        self._write("00-Inbox/unprocessed/move-me.md", "move content\n")

    def tearDown(self):
        if self._previous_vault is None:
            os.environ.pop("OBSIDIAN_VAULT_PATH", None)
        else:
            os.environ["OBSIDIAN_VAULT_PATH"] = self._previous_vault
        if self._previous_policy is None:
            os.environ.pop("OBSIDIAN_POLICY_PATH", None)
        else:
            os.environ["OBSIDIAN_POLICY_PATH"] = self._previous_policy
        if self._previous_state_dir is None:
            os.environ.pop("OBSIDIAN_SUITE_STATE_DIR", None)
        else:
            os.environ["OBSIDIAN_SUITE_STATE_DIR"] = self._previous_state_dir
        self._tmp.cleanup()

    def _write(self, relative, content):
        path = os.path.join(self.vault, *relative.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)

    def _path(self, relative):
        return os.path.join(self.vault, *relative.split("/"))

    def _run(self, *args):
        import subprocess
        python = sys.executable
        result = subprocess.run(
            [python, MARK_PY] + list(args),
            capture_output=True,
            text=True,
            cwd=self.vault,
        )
        return result

    def _build_move_manifest(self):
        return transaction.build_manifest(
            self.vault,
            [
                {
                    "operation_id": "10-move",
                    "type": "move",
                    "source": "00-Inbox/unprocessed/move-me.md",
                    "target": "20-Areas/moved.md",
                }
            ],
            policy.load_policy(self.vault)["policy_version"],
            "routing/move",
            0.95,
        )

    def _accept_and_drop(self, manifest):
        manifest_path = os.path.join(self.base, "manifest.json")
        with open(manifest_path, "w", encoding="utf-8") as handle:
            json.dump(manifest, handle)
        self._run("accept", "--capability", "lifecycle", "--manifest-file", manifest_path)
        self._run("drop", "--capability", "lifecycle", "--manifest", manifest["manifest_id"])
        return manifest_path

    def test_apply_consumes_capability_and_moves_file(self):
        manifest = self._build_move_manifest()
        manifest_path = self._accept_and_drop(manifest)
        output_path = os.path.join(self.base, "applied.json")

        result = self._run(
            "apply",
            "--manifest-file", manifest_path,
            "--output", output_path,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(os.path.isfile(output_path))
        self.assertTrue(os.path.isfile(self._path("20-Areas/moved.md")))
        self.assertFalse(os.path.exists(self._path("00-Inbox/unprocessed/move-me.md")))
        self.assertIsNone(state.find_dropped_manifest_capability(manifest["manifest_id"]))

    def test_apply_fails_without_dropped_capability(self):
        manifest = self._build_move_manifest()
        manifest_path = os.path.join(self.base, "manifest.json")
        with open(manifest_path, "w", encoding="utf-8") as handle:
            json.dump(manifest, handle)
        output_path = os.path.join(self.base, "applied.json")

        result = self._run(
            "apply",
            "--manifest-file", manifest_path,
            "--output", output_path,
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("capability_not_dropped", result.stderr)
        self.assertFalse(os.path.exists(self._path("20-Areas/moved.md")))

    def test_verify_exits_zero_for_clean_apply(self):
        manifest = self._build_move_manifest()
        manifest_path = self._accept_and_drop(manifest)
        output_path = os.path.join(self.base, "applied.json")
        self._run("apply", "--manifest-file", manifest_path, "--output", output_path)

        result = self._run("verify", "--manifest-file", output_path)

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_verify_exits_nonzero_on_drift(self):
        manifest = self._build_move_manifest()
        manifest_path = self._accept_and_drop(manifest)
        output_path = os.path.join(self.base, "applied.json")
        self._run("apply", "--manifest-file", manifest_path, "--output", output_path)
        self._write("20-Areas/moved.md", "tampered content\n")

        result = self._run("verify", "--manifest-file", output_path)

        self.assertNotEqual(result.returncode, 0)

    def test_rollback_restores_file_and_consumes_capability(self):
        manifest = self._build_move_manifest()
        manifest_path = self._accept_and_drop(manifest)
        output_path = os.path.join(self.base, "applied.json")
        apply_result = self._run(
            "apply", "--manifest-file", manifest_path, "--output", output_path
        )
        self.assertEqual(apply_result.returncode, 0, apply_result.stderr)
        with open(output_path, encoding="utf-8") as f:
            applied = json.load(f)
        backup_root = applied["backup_root"]

        rollback_manifest = os.path.join(self.base, "rollback-manifest.json")
        rollback_manifest_data = transaction.build_manifest(
            self.vault,
            [
                {
                    "operation_id": "20-rollback",
                    "type": "move",
                    "source": "20-Areas/moved.md",
                    "target": "00-Inbox/unprocessed/move-me.md",
                }
            ],
            policy.load_policy(self.vault)["policy_version"],
            "rollback",
            1.0,
        )
        with open(rollback_manifest, "w", encoding="utf-8") as handle:
            json.dump(rollback_manifest_data, handle)
        self._run("accept", "--capability", "rollback", "--manifest-file", rollback_manifest)
        self._run("drop", "--capability", "rollback", "--manifest", rollback_manifest_data["manifest_id"])

        result = self._run(
            "rollback",
            "--backup-root", backup_root,
            "--manifest", rollback_manifest_data["manifest_id"],
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(os.path.isfile(self._path("00-Inbox/unprocessed/move-me.md")))
        self.assertFalse(os.path.exists(self._path("20-Areas/moved.md")))


if __name__ == "__main__":
    unittest.main()