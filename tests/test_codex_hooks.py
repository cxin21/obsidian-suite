import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
PRE = ROOT / "hooks" / "codex-pre-write-guard.py"
POST = ROOT / "hooks" / "codex-post-write-processor.py"
PROMPT = ROOT / "hooks" / "prompt-intent.py"
SKILL = ROOT / "hooks" / "pre-skill-marker.py"


class CodexHookTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.vault = self.root / "vault"
        (self.vault / "00-Inbox" / "unprocessed").mkdir(parents=True)
        (self.vault / ".obsidian").mkdir()
        self.state_dir = self.root / "state"
        self.env = os.environ.copy()
        self.env["OBSIDIAN_VAULT_PATH"] = str(self.vault)
        self.env["OBSIDIAN_SUITE_STATE_DIR"] = str(self.state_dir)
        self.env["PYTHONUTF8"] = "1"

    def tearDown(self):
        self.tempdir.cleanup()

    def run_hook(self, script, payload):
        return subprocess.run(
            [sys.executable, "-X", "utf8", str(script)],
            input=json.dumps(payload, ensure_ascii=False),
            text=True,
            capture_output=True,
            env=self.env,
            check=False,
        )

    def patch_add(self, target):
        return f"""*** Begin Patch
*** Add File: {target}
+---
+title: Valid capture
+created: 2026-08-04
+status: draft
+okm: dated
+kind: knowledge
+valid_until: 2026-12-31
+tags: [test, codex, capture]
+confidence: 0.9
+summary: A governed Codex capture.
+source: test
+---
+# Valid capture
*** End Patch"""

    def test_direct_vault_patch_is_denied_until_writing_skill_drops_capability(self):
        target = self.vault / "00-Inbox" / "unprocessed" / "valid.md"
        payload = {
            "session_id": "test-session",
            "tool_name": "apply_patch",
            "cwd": str(self.root),
            "tool_input": {"command": self.patch_add(target)},
        }

        denied = self.run_hook(PRE, payload)
        decision = json.loads(denied.stdout)["hookSpecificOutput"]
        self.assertEqual(decision["permissionDecision"], "deny")
        self.assertIn("capability_required", decision["permissionDecisionReason"])

        skill = self.run_hook(
            SKILL,
            {
                "session_id": "test-session",
                "tool_name": "Skill",
                "tool_input": {"skill": "obsidian-suite:writing"},
            },
        )
        self.assertEqual(skill.returncode, 0)

        allowed = self.run_hook(PRE, payload)
        allowed_decision = json.loads(allowed.stdout)["hookSpecificOutput"]
        self.assertEqual(allowed_decision["permissionDecision"], "allow")

    def test_delete_is_denied(self):
        target = self.vault / "00-Inbox" / "unprocessed" / "delete.md"
        payload = {
            "session_id": "test-session",
            "tool_name": "apply_patch",
            "cwd": str(self.root),
            "tool_input": {
                "command": f"*** Begin Patch\n*** Delete File: {target}\n*** End Patch"
            },
        }
        result = self.run_hook(PRE, payload)
        decision = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertEqual(decision["permissionDecision"], "deny")
        self.assertIn("delete", decision["permissionDecisionReason"])

    def test_post_hook_records_successful_vault_patch(self):
        target = self.vault / "00-Inbox" / "unprocessed" / "logged.md"
        payload = {
            "session_id": "test-session",
            "tool_name": "apply_patch",
            "cwd": str(self.root),
            "tool_input": {"command": self.patch_add(target)},
        }
        result = self.run_hook(POST, payload)
        self.assertEqual(result.returncode, 0)
        state_files = list(self.state_dir.glob("state-*.json"))
        self.assertEqual(len(state_files), 1)
        state = json.loads(state_files[0].read_text(encoding="utf-8"))
        self.assertEqual(state["writes"][-1]["path"], str(target))

    def test_prompt_hook_returns_codex_context(self):
        result = self.run_hook(
            PROMPT,
            {"session_id": "test-session", "prompt": "帮我记一下这个结论"},
        )
        output = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertEqual(output["hookEventName"], "UserPromptSubmit")
        self.assertIn("obsidian-suite:writing", output["additionalContext"])


if __name__ == "__main__":
    unittest.main()
