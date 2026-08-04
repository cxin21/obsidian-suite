import json
import os
import tempfile
import unittest


import tests.helpers as h


class OnboardingHookTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = os.path.join(self._tmp.name, "vault")
        self.state = os.path.join(self._tmp.name, "state")
        os.makedirs(os.path.join(self.vault, ".obsidian"))

    def tearDown(self):
        self._tmp.cleanup()

    def test_capture_prompt_explains_missing_vault_configuration(self):
        result = h.run_hook(
            "prompt-intent.py",
            {"prompt": "\u8bb0\u5f55\u8fd9\u4e2a\u51b3\u5b9a"},
            {"OBSIDIAN_VAULT_PATH": "", "OBSIDIAN_SUITE_STATE_DIR": self.state},
        )

        self.assertEqual(result.returncode, 0)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["obsidian_suite"]["intent"], "capture")
        self.assertEqual(payload["obsidian_suite"]["onboarding"]["status"], "needs_setup")
        self.assertEqual(payload["obsidian_suite"]["onboarding"]["formal_writes"], "blocked")
        self.assertIn("OBSIDIAN_VAULT_PATH", payload["hookSpecificOutput"]["additionalContext"])
        self.assertFalse(os.path.exists(self.state))

    def test_capture_prompt_explains_policy_missing_capture_only_mode(self):
        result = h.run_hook(
            "prompt-intent.py",
            {"prompt": "\u8bb0\u5f55\u8fd9\u4e2a\u51b3\u5b9a"},
            {
                "OBSIDIAN_VAULT_PATH": self.vault,
                "OBSIDIAN_SUITE_STATE_DIR": self.state,
            },
        )

        self.assertEqual(result.returncode, 0)
        payload = json.loads(result.stdout)
        self.assertEqual(
            payload["obsidian_suite"]["onboarding"]["status"],
            "policy_missing",
        )
        self.assertIn("formal writes remain blocked", payload["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(payload["obsidian_suite"]["onboarding"]["source_errors"][0].split(":", 1)[0], "missing_source_document")


if __name__ == "__main__":
    unittest.main()
