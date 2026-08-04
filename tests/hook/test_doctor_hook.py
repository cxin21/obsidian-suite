import json
import os
import tempfile
import unittest

import tests.helpers as h


class DoctorHookTest(unittest.TestCase):
    def test_fresh_install_without_vault_is_read_only_and_actionable(self):
        with tempfile.TemporaryDirectory() as state:
            result = h.run_hook(
                "doctor.py",
                {},
                {"OBSIDIAN_VAULT_PATH": "", "OBSIDIAN_SUITE_STATE_DIR": state},
            )
            self.assertEqual(result.returncode, 0)
            payload = json.loads(result.stdout)

        self.assertEqual(payload["status"], "needs_setup")
        self.assertTrue(payload["read_only"])
        self.assertIn("VaultContext", payload["checks"])
        self.assertFalse(os.path.exists(state))

    def test_configured_vault_without_owned_policy_is_capture_only(self):
        with tempfile.TemporaryDirectory() as directory:
            vault = os.path.join(directory, "vault")
            state = os.path.join(directory, "state")
            os.makedirs(os.path.join(vault, ".obsidian"))
            result = h.run_hook(
                "doctor.py",
                {},
                {"OBSIDIAN_VAULT_PATH": vault, "OBSIDIAN_SUITE_STATE_DIR": state},
            )

        self.assertEqual(result.returncode, 0)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["status"], "policy_missing")
        self.assertEqual(payload["mode"], "capture_only")
        self.assertTrue(payload["read_only"])
        self.assertTrue(any(step for step in payload["next_steps"] if "vault-policy" in step))
        self.assertFalse(os.path.exists(state))


if __name__ == "__main__":
    unittest.main()
