import os
import json
import hashlib
import shutil
import sys
import tempfile
import unittest


ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "hooks", "lib"))

import config
import onboarding
import policy


class OnboardingStatusTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = os.path.join(self._tmp.name, "vault")
        os.makedirs(os.path.join(self.vault, ".obsidian"))
        self._previous_vault = os.environ.get("OBSIDIAN_VAULT_PATH")
        os.environ.pop("OBSIDIAN_VAULT_PATH", None)
        config.reset_cache()

    def tearDown(self):
        if self._previous_vault is None:
            os.environ.pop("OBSIDIAN_VAULT_PATH", None)
        else:
            os.environ["OBSIDIAN_VAULT_PATH"] = self._previous_vault
        config.reset_cache()
        self._tmp.cleanup()

    def test_no_vault_is_explicitly_needs_setup(self):
        result = onboarding.inspect()

        self.assertEqual(result["status"], "needs_setup")
        self.assertEqual(result["vault_count"], 0)
        self.assertEqual(result["formal_writes"], "blocked")
        self.assertIn("OBSIDIAN_VAULT_PATH", " ".join(result["next_steps"]))

    def test_vault_without_source_documents_is_capture_only(self):
        os.environ["OBSIDIAN_VAULT_PATH"] = self.vault
        config.reset_cache()

        result = onboarding.inspect()

        self.assertEqual(result["status"], "policy_missing")
        self.assertEqual(result["vault_count"], 1)
        self.assertEqual(result["formal_writes"], "blocked")
        self.assertTrue(any(error.startswith("missing_source_document:") for error in result["source_errors"]))

    def test_nonexistent_configured_vault_is_blocked_not_capture_only(self):
        missing = os.path.join(self._tmp.name, "does-not-exist")
        os.environ["OBSIDIAN_VAULT_PATH"] = missing
        config.reset_cache()

        result = onboarding.inspect()

        self.assertEqual(result["status"], "needs_setup")
        self.assertEqual(result["formal_writes"], "blocked")
        self.assertIn("vault_not_found", result["source_errors"])

    def test_synced_source_documents_make_formal_workflows_ready(self):
        os.environ["OBSIDIAN_VAULT_PATH"] = self.vault
        docs = os.path.join(self.vault, "docs")
        os.makedirs(docs)
        policy_path = os.path.join(ROOT, "docs", "vault-policy.yaml")
        shutil.copyfile(policy_path, os.path.join(docs, "vault-policy.yaml"))
        with open(policy_path, encoding="utf-8") as handle:
            contract = json.load(handle)
        digest = policy.policy_digest(contract)
        metadata = (
            "<!-- governance-metadata\n"
            "contract_id: obsidian-suite.vault\n"
            "policy_version: 1\n"
            "policy_digest: " + digest + "\n"
            "source_role: projection\n"
            "-->\n"
        )
        for name in ("FILE-ROUTING-GUIDE.md", "FILE-CONTENT-SPEC.md"):
            with open(os.path.join(docs, name), "w", encoding="utf-8") as handle:
                handle.write(metadata)
        config.reset_cache()

        result = onboarding.inspect()

        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["formal_writes"], "enabled")
        self.assertEqual(result["source_errors"], [])


if __name__ == "__main__":
    unittest.main()
