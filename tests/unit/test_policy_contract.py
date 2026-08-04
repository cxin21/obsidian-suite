import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
sys.path.insert(0, os.path.join(ROOT, "hooks", "lib"))

import policy
import vault_context


class PolicyContractTest(unittest.TestCase):
    def _vault(self, parent):
        root = os.path.join(parent, "vault")
        os.makedirs(os.path.join(root, ".obsidian"))
        return root

    def _copy_policy(self, directory):
        source = os.path.join(ROOT, "docs", "vault-policy.yaml")
        target = os.path.join(directory, "policy.yaml")
        shutil.copyfile(source, target)
        return target

    def test_bundled_policy_is_diagnostic_fallback_and_not_ready(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self._vault(directory)
            with mock.patch.dict(os.environ, {"OBSIDIAN_VAULT_PATH": root}, clear=False):
                os.environ.pop("OBSIDIAN_POLICY_PATH", None)
                context = vault_context.resolve_vault_context([root])
                contract = policy.load_policy_contract(context)

        self.assertEqual(contract.status, "policy_missing")
        self.assertEqual(contract.source_role, "bundled_fallback")
        self.assertIsNotNone(contract.policy)
        self.assertEqual(contract.policy_digest, policy.policy_digest(contract.policy))

    def test_missing_vault_context_is_needs_setup_not_policy_missing(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = os.path.join(directory, "missing")
            with mock.patch.dict(os.environ, {"OBSIDIAN_VAULT_PATH": missing}, clear=False):
                context = vault_context.resolve_vault_context()
                contract = policy.load_policy_contract(context)

        self.assertEqual(contract.status, "needs_setup")
        self.assertIsNone(contract.source_path)
        self.assertIn("vault_not_found", contract.errors)

    def test_explicit_policy_with_unsynchronized_sources_is_projection_drift(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self._vault(directory)
            policy_path = self._copy_policy(directory)
            with mock.patch.dict(
                os.environ,
                {"OBSIDIAN_VAULT_PATH": root, "OBSIDIAN_POLICY_PATH": policy_path},
                clear=False,
            ):
                context = vault_context.resolve_vault_context([root])
                contract = policy.load_policy_contract(context)

        self.assertEqual(contract.status, "projection_drift")
        self.assertEqual(contract.source_role, "vault_policy")
        self.assertTrue(any(error.startswith("missing_source_document:") for error in contract.errors))

    def test_malformed_explicit_policy_is_invalid_and_never_ready(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self._vault(directory)
            policy_path = os.path.join(directory, "malformed.yaml")
            with open(policy_path, "w", encoding="utf-8") as handle:
                handle.write("{not-json")
            with mock.patch.dict(
                os.environ,
                {"OBSIDIAN_VAULT_PATH": root, "OBSIDIAN_POLICY_PATH": policy_path},
                clear=False,
            ):
                context = vault_context.resolve_vault_context([root])
                contract = policy.load_policy_contract(context)

        self.assertEqual(contract.status, "policy_invalid")
        self.assertIsNone(contract.policy)
        self.assertTrue(any(error.startswith("malformed_policy:") for error in contract.errors))

    def test_source_metadata_binds_contract_and_digest(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self._vault(directory)
            docs = os.path.join(root, "docs")
            os.makedirs(docs)
            policy_path = self._copy_policy(directory)
            with open(policy_path, encoding="utf-8") as handle:
                loaded = json.load(handle)
            digest = policy.policy_digest(loaded)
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
            with mock.patch.dict(
                os.environ,
                {"OBSIDIAN_VAULT_PATH": root, "OBSIDIAN_POLICY_PATH": policy_path},
                clear=False,
            ):
                context = vault_context.resolve_vault_context([root])
                contract = policy.load_policy_contract(context)

        self.assertEqual(contract.status, "ready")
        self.assertEqual(contract.errors, ())

    def test_wrong_source_role_is_projection_drift(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self._vault(directory)
            docs = os.path.join(root, "docs")
            os.makedirs(docs)
            policy_path = self._copy_policy(directory)
            with open(policy_path, encoding="utf-8") as handle:
                loaded = json.load(handle)
            metadata = (
                "<!-- governance-metadata\n"
                "contract_id: obsidian-suite.vault\n"
                "policy_version: 1\n"
                "policy_digest: " + policy.policy_digest(loaded) + "\n"
                "source_role: not-a-projection\n"
                "-->\n"
            )
            for name in ("FILE-ROUTING-GUIDE.md", "FILE-CONTENT-SPEC.md"):
                with open(os.path.join(docs, name), "w", encoding="utf-8") as handle:
                    handle.write(metadata)
            with mock.patch.dict(
                os.environ,
                {"OBSIDIAN_VAULT_PATH": root, "OBSIDIAN_POLICY_PATH": policy_path},
                clear=False,
            ):
                context = vault_context.resolve_vault_context([root])
                contract = policy.load_policy_contract(context)

        self.assertEqual(contract.status, "projection_drift")
        self.assertTrue(contract.errors)


if __name__ == "__main__":
    unittest.main()
