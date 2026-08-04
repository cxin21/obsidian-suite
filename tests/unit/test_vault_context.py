import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
sys.path.insert(0, os.path.join(ROOT, "hooks", "lib"))

import vault_context


class VaultContextTest(unittest.TestCase):
    def _vault(self, parent, name):
        root = os.path.join(parent, name)
        os.makedirs(os.path.join(root, ".obsidian"))
        return root

    def test_explicit_environment_configuration_wins_cwd_discovery(self):
        with tempfile.TemporaryDirectory() as directory:
            configured = self._vault(directory, "configured")
            discovered = self._vault(directory, "discovered")
            with mock.patch.dict(os.environ, {"OBSIDIAN_VAULT_PATH": configured}, clear=False), \
                    mock.patch("vault_context.os.getcwd", return_value=discovered):
                context = vault_context.resolve_vault_context()

        self.assertEqual(context.root_abs, os.path.abspath(configured))
        self.assertEqual(context.configuration_source, "env")
        self.assertTrue(context.configured)
        self.assertTrue(context.exists)
        self.assertFalse(context.ambiguity)

    def test_case_variants_share_one_stable_vault_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self._vault(directory, "Vault")
            with mock.patch.dict(os.environ, {"OBSIDIAN_VAULT_PATH": root}, clear=False):
                first = vault_context.resolve_vault_context()
            with mock.patch.dict(os.environ, {"OBSIDIAN_VAULT_PATH": root.upper()}, clear=False):
                second = vault_context.resolve_vault_context()

        self.assertEqual(first.vault_id, second.vault_id)
        self.assertEqual(first.root_canonical, second.root_canonical)

    def test_multiple_configured_vaults_are_ambiguous_without_target(self):
        with tempfile.TemporaryDirectory() as directory:
            first = self._vault(directory, "first")
            second = self._vault(directory, "second")
            configured = os.pathsep.join((first, second))
            with mock.patch.dict(os.environ, {"OBSIDIAN_VAULT_PATH": configured}, clear=False):
                context = vault_context.resolve_vault_context()

        self.assertIsNone(context.root_abs)
        self.assertTrue(context.configured)
        self.assertIn("ambiguous_vault_configuration", context.ambiguity)

    def test_target_selects_one_vault_from_multiple_configured_vaults(self):
        with tempfile.TemporaryDirectory() as directory:
            first = self._vault(directory, "first")
            second = self._vault(directory, "second")
            target = os.path.join(second, "note.md")
            configured = os.pathsep.join((first, second))
            with mock.patch.dict(os.environ, {"OBSIDIAN_VAULT_PATH": configured}, clear=False):
                context = vault_context.resolve_vault_context([target])

        self.assertEqual(context.root_abs, os.path.abspath(second))
        self.assertEqual(context.configuration_source, "env")
        self.assertTrue(context.is_vault_path(target))
        self.assertEqual(context.scope_of(target), "governed")
        self.assertEqual(context.scope_of(os.path.join(directory, "outside.md")), "external")

    def test_missing_explicit_vault_is_reported_without_being_treated_as_ready(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = os.path.join(directory, "missing")
            with mock.patch.dict(os.environ, {"OBSIDIAN_VAULT_PATH": missing}, clear=False):
                context = vault_context.resolve_vault_context()

        self.assertEqual(context.root_abs, os.path.abspath(missing))
        self.assertTrue(context.configured)
        self.assertFalse(context.exists)
        self.assertFalse(context.is_reparse_free)
        self.assertFalse(context.is_vault_path(os.path.join(missing, "note.md")))

    def test_reparse_point_vault_is_not_governed(self):
        with tempfile.TemporaryDirectory() as directory:
            real_root = self._vault(directory, "real")
            link_root = os.path.join(directory, "link")
            try:
                os.symlink(real_root, link_root, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("symlink creation is unavailable")
            with mock.patch.dict(os.environ, {"OBSIDIAN_VAULT_PATH": link_root}, clear=False):
                context = vault_context.resolve_vault_context()

        self.assertFalse(context.is_reparse_free)
        self.assertIn("reparse_point_in_vault_path", context.ambiguity)
        self.assertFalse(context.is_vault_path(os.path.join(link_root, "note.md")))

    def test_reparse_detector_failure_is_fail_closed_even_without_os_symlink_support(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self._vault(directory, "vault")
            with mock.patch.dict(os.environ, {"OBSIDIAN_VAULT_PATH": root}, clear=False), \
                    mock.patch("vault_context._reparse_attributes", return_value=True):
                context = vault_context.resolve_vault_context()

        self.assertFalse(context.is_reparse_free)
        self.assertIn("reparse_point_in_vault_path", context.ambiguity)
        self.assertEqual(context.classify_path(os.path.join(root, "note.md")), "external")


if __name__ == "__main__":
    unittest.main()
