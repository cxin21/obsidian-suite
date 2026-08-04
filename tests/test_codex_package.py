import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class CodexPackageContractTests(unittest.TestCase):
    def test_codex_manifest_declares_skills_and_codex_hooks(self):
        manifest_path = ROOT / ".codex-plugin" / "plugin.json"
        hooks_path = ROOT / "hooks" / "codex-hooks.json"

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        hooks = json.loads(hooks_path.read_text(encoding="utf-8"))

        self.assertEqual(manifest["name"], "obsidian-suite")
        self.assertEqual(manifest["skills"], "./skills/")
        self.assertEqual(manifest["hooks"], "./hooks/codex-hooks.json")
        self.assertTrue((ROOT / "config" / "codex.json").is_file())
        self.assertTrue(
            any(
                item.get("id") == "obsidian-suite:codex-pre-write-guard"
                for item in hooks["hooks"]["PreToolUse"]
            )
        )
        self.assertTrue(
            (ROOT / "hooks" / "codex-pre-write-guard.py").is_file()
        )

    def test_readme_documents_codex_installation_as_primary_path(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")

        self.assertIn("Codex", readme)
        self.assertIn("codex plugin marketplace add", readme)
        self.assertIn("codex plugin add", readme)
        self.assertNotIn("面向 Claude Code 的受治理", readme)


if __name__ == "__main__":
    unittest.main()
