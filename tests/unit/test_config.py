import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "hooks", "lib"))
import config

class ConfigTest(unittest.TestCase):
    def setUp(self):
        config.reset_cache()
        self._env = os.environ.get("OBSIDIAN_VAULT_PATH")
        os.environ.pop("OBSIDIAN_VAULT_PATH", None)
        self._cwd = os.getcwd()

    def tearDown(self):
        config.reset_cache()
        os.chdir(self._cwd)
        if self._env is None:
            os.environ.pop("OBSIDIAN_VAULT_PATH", None)
        else:
            os.environ["OBSIDIAN_VAULT_PATH"] = self._env

    def test_env_priority(self):
        os.environ["OBSIDIAN_VAULT_PATH"] = "C:/vaultA"
        self.assertEqual(config.resolve_vaults(), ["C:/vaultA"])

    def test_env_multi_vault(self):
        os.environ["OBSIDIAN_VAULT_PATH"] = "C:/vaultA,D:/vaultB"
        self.assertEqual(config.resolve_vaults(), ["C:/vaultA", "D:/vaultB"])

    def test_auto_discovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, ".obsidian"))
            os.chdir(tmp)
            try:
                self.assertEqual(config.resolve_vaults(), [tmp.replace("\\", "/")])
            finally:
                os.chdir(self._cwd)

    def test_no_vault_returns_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.chdir(tmp)
            try:
                self.assertEqual(config.resolve_vaults(), [])
            finally:
                os.chdir(self._cwd)

    def test_is_vault_path_membership(self):
        os.environ["OBSIDIAN_VAULT_PATH"] = "C:/vaultA"
        self.assertTrue(config.is_vault_path("C:/vaultA/note.md"))
        self.assertTrue(config.is_vault_path("C:/vaultA"))
        self.assertFalse(config.is_vault_path("C:/vaultB/note.md"))
        self.assertFalse(config.is_vault_path(""))

    def test_vault_root_of(self):
        os.environ["OBSIDIAN_VAULT_PATH"] = "C:/vaultA"
        self.assertEqual(config.vault_root_of("C:/vaultA/20-Areas/x.md"), "C:/vaultA")
        self.assertIsNone(config.vault_root_of("C:/other/x.md"))

if __name__ == "__main__":
    unittest.main()
