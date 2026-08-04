import hashlib
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
import tests.helpers as h


VALID_NOTE = """---
okm: timeless
title: Alpha Note
created: 2026-08-03
tags: [alpha, note, test]
status: active
kind: knowledge
---
# Alpha
"""

EVENT_FIXTURES = json.loads(
    json.dumps(
        {
            "Write": {
                "tool_name": "Write",
                "tool_input": {
                    "file_path": "{vault}/00-Inbox/unprocessed/new.md",
                    "content": VALID_NOTE,
                },
            },
            "Edit": {
                "tool_name": "Edit",
                "tool_input": {
                    "file_path": "{vault}/20-Areas/edit.md",
                    "old_string": "okm: timeless",
                    "new_string": "",
                },
            },
            "MultiEdit": {
                "tool_name": "MultiEdit",
                "tool_input": {
                    "edits": [
                        {
                            "file_path": "{vault}/10-Projects/alpha/multi.md",
                            "old_string": "okm: timeless",
                            "new_string": "",
                        }
                    ]
                },
            },
            "Skill": {
                "tool_name": "Skill",
                "tool_input": {"skill": "obsidian-suite:writing"},
            },
            "Stop": {"hook_event_name": "Stop"},
        }
    )
)


class GovernanceFlowHookTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = self._tmp.name
        self.vault = os.path.join(self.base, "vault")
        self.state_dir = os.path.join(self.base, "state")
        for relative in (
            "00-Inbox/unprocessed",
            "10-Projects/alpha",
            "20-Areas",
            "docs",
        ):
            os.makedirs(os.path.join(self.vault, *relative.split("/")))
        self.policy_path = os.path.join(self.base, "policy.json")
        with open(os.path.join(h.PLUGIN_ROOT, "docs", "vault-policy.yaml"), encoding="utf-8") as handle:
            self.policy = json.load(handle)
        with open(self.policy_path, "w", encoding="utf-8") as handle:
            json.dump(self.policy, handle)
        metadata = "<!-- governance-metadata policy_version: 1 -->\n"
        for source in self.policy["source_documents"]:
            with open(
                os.path.join(self.vault, *source.split("/")),
                "w",
                encoding="utf-8",
            ) as handle:
                handle.write(metadata + "# Synced source\n")
        self.env = {
            "OBSIDIAN_VAULT_PATH": self.vault,
            "OBSIDIAN_SUITE_STATE_DIR": self.state_dir,
            "OBSIDIAN_POLICY_PATH": self.policy_path,
        }

    def tearDown(self):
        self._tmp.cleanup()

    def _fixture(self, name):
        return json.loads(json.dumps(EVENT_FIXTURES[name]).replace("{vault}", self.vault.replace("\\", "/")))

    def _governance(self, result):
        payload = json.loads(result.stdout)
        self.assertIn("governance", payload)
        governance = payload["governance"]
        base_keys = {
            "decision",
            "reason_codes",
            "policy_version",
            "capability",
            "target",
            "event_id",
        }
        self.assertTrue(base_keys.issubset(governance))
        if "evaluation" in governance:
            self.assertEqual(
                set(governance),
                base_keys
                | {
                    "policy_digest", "policy_status", "evaluation", "degraded",
                    "evaluation_date",
                },
            )
        self.assertIsInstance(governance["reason_codes"], list)
        self.assertTrue(governance["event_id"])
        return governance

    def _drift_policy_source(self):
        with open(
            os.path.join(self.vault, "docs", "FILE-CONTENT-SPEC.md"),
            "w",
            encoding="utf-8",
        ) as handle:
            handle.write("# Missing policy metadata\n")

    def _state(self):
        names = [name for name in os.listdir(self.state_dir) if name.startswith("state-")]
        self.assertEqual(len(names), 1)
        path = os.path.join(self.state_dir, names[0])
        with open(path, encoding="utf-8") as handle:
            return path, json.load(handle)

    def _write_file(self, relative, content=VALID_NOTE):
        path = os.path.join(self.vault, *relative.split("/"))
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(content)
        return path

    def test_write_hard_error_returns_structured_block_before_capability(self):
        payload = self._fixture("Write")
        payload["tool_input"]["content"] = VALID_NOTE.replace("okm: timeless\n", "")

        result = h.run_hook("pre-write-guard.py", payload, self.env)

        governance = self._governance(result)
        self.assertEqual(governance["decision"], "deny")
        self.assertIn("missing_required:okm", governance["reason_codes"])
        self.assertEqual(governance["policy_version"], 1)
        self.assertEqual(governance["capability"], "writing")
        self.assertEqual(governance["target"], payload["tool_input"]["file_path"])
        _, value = self._state()
        self.assertEqual(value["events"][-1]["event"], "governance_blocked")
        self.assertRegex(governance["evaluation_date"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertEqual(
            governance["evaluation"]["as_of"], governance["evaluation_date"]
        )

    def test_unmapped_formal_path_blocks_before_capability(self):
        """Catches a no-rule formal path being promoted through Inbox fallback."""
        payload = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": os.path.join(self.vault, "50-Unmapped", "note.md"),
                "content": VALID_NOTE,
            },
        }

        governance = self._governance(
            h.run_hook("pre-write-guard.py", payload, self.env)
        )

        self.assertEqual(governance["decision"], "deny")
        self.assertIn("route_target_unresolved", governance["reason_codes"])
        self.assertEqual(governance["evaluation"]["decision"], "block")
        self.assertIsNone(governance["evaluation"]["route"]["rule_id"])

    def test_edit_hard_error_validates_reconstructed_target(self):
        self._write_file("20-Areas/edit.md")

        result = h.run_hook("pre-write-guard.py", self._fixture("Edit"), self.env)

        governance = self._governance(result)
        self.assertEqual(governance["decision"], "deny")
        self.assertIn("missing_required:okm", governance["reason_codes"])

    def test_multiedit_hard_error_validates_reconstructed_target(self):
        self._write_file("10-Projects/alpha/multi.md")

        result = h.run_hook("pre-write-guard.py", self._fixture("MultiEdit"), self.env)

        governance = self._governance(result)
        self.assertEqual(governance["decision"], "deny")
        self.assertIn("missing_required:okm", governance["reason_codes"])

    def test_formal_target_never_downgrades_missing_required_metadata(self):
        payload = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": os.path.join(self.vault, "20-Areas", "formal.md"),
                "capability": "lifecycle",
                "content": "---\nokm: timeless\nkind: knowledge\n---\n# Incomplete",
            },
        }

        governance = self._governance(
            h.run_hook("pre-write-guard.py", payload, self.env)
        )

        self.assertEqual(governance["decision"], "deny")
        self.assertIn("missing_required:title", governance["reason_codes"])

    def test_formal_policy_source_drift_blocks_before_note_evaluation(self):
        """Catches formal writes evaluating content after source authority failed."""
        self._drift_policy_source()
        payload = {
            "tool_name": "Write",
            "tool_input": {
                "file_path": os.path.join(
                    self.vault, "10-Projects", "alpha", "formal.md"
                ),
                "capability": "lifecycle",
                "content": "not frontmatter",
            },
        }

        governance = self._governance(
            h.run_hook("pre-write-guard.py", payload, self.env)
        )

        self.assertEqual(governance["decision"], "deny")
        self.assertIn("policy_source_blocked", governance["reason_codes"])
        self.assertNotIn("malformed_frontmatter", governance["reason_codes"])
        self.assertIsNone(governance["evaluation"])
        _, value = self._state()
        self.assertEqual(value["events"][-1]["event"], "policy_source_blocked")

    def test_inbox_source_drift_is_explicitly_degraded_and_noncanonical(self):
        """Catches degraded Capture being mislabeled as canonical authority."""
        self._drift_policy_source()
        h.run_hook("pre-skill-marker.py", self._fixture("Skill"), self.env)

        governance = self._governance(
            h.run_hook("pre-write-guard.py", self._fixture("Write"), self.env)
        )

        self.assertEqual(governance["decision"], "allow")
        self.assertTrue(governance["degraded"])
        self.assertEqual(
            governance["evaluation"]["route"]["status"], "pending_review"
        )
        self.assertEqual(
            governance["evaluation"]["authority"]["status"], "temporary"
        )

    def test_writing_inbox_never_downgrades_required_metadata(self):
        payload = self._fixture("Write")
        payload["tool_input"]["capability"] = "writing"
        payload["tool_input"]["content"] = "---\nokm: timeless\nkind: knowledge\n---\n# Incomplete"

        governance = self._governance(
            h.run_hook("pre-write-guard.py", payload, self.env)
        )

        self.assertEqual(governance["decision"], "deny")
        for field in ("title", "created", "tags", "status"):
            self.assertIn("missing_required:" + field, governance["reason_codes"])

    def test_policy_warning_is_logged_and_allows_only_with_capability(self):
        self.policy["advisory_note"] = "review this policy extension"
        with open(self.policy_path, "w", encoding="utf-8") as handle:
            json.dump(self.policy, handle)
        payload = self._fixture("Write")

        denied = self._governance(h.run_hook("pre-write-guard.py", payload, self.env))
        self.assertEqual(denied["decision"], "deny")
        self.assertIn("capability_required:writing:create", denied["reason_codes"])

        skill = self._governance(
            h.run_hook("pre-skill-marker.py", self._fixture("Skill"), self.env)
        )
        self.assertEqual(skill["decision"], "allow")
        self.assertEqual(skill["capability"], "writing")

        allowed = self._governance(h.run_hook("pre-write-guard.py", payload, self.env))
        self.assertEqual(allowed["decision"], "allow")
        self.assertIn("unknown_top_level_key:advisory_note", allowed["reason_codes"])
        _, value = self._state()
        self.assertEqual(value["events"][-1]["event"], "governance_warned")

    def test_post_write_records_policy_route_validator_and_quadrant_metadata(self):
        payload = self._fixture("Write")
        self._write_file("00-Inbox/unprocessed/new.md")

        h.run_hook("post-write-processor.py", payload, self.env)

        _, value = self._state()
        self.assertTrue(value["events"])
        event = value["events"][-1]
        self.assertEqual(event["event"], "governance_post_write")
        self.assertEqual(event["policy_version"], 1)
        self.assertRegex(event["policy_digest"], r"^[0-9a-f]{64}$")
        self.assertEqual(event["policy_digest"], event["decision_result"]["policy_digest"])
        self.assertRegex(event["evaluation_date"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertEqual(event["decision_result"]["as_of"], event["evaluation_date"])
        self.assertEqual(
            set(event["route_decision"]),
            {
                "status", "target", "owner", "confidence", "reasons", "quadrant",
                "rule_id", "matched_rules",
            },
        )
        self.assertEqual(
            set(event["validator_result"]),
            {"hard_errors", "warnings", "exempt", "lifecycle"},
        )
        self.assertEqual(event["quadrant"], event["route_decision"]["quadrant"])
        self.assertEqual(event["decision"], event["decision_result"]["decision"])
        self.assertEqual(event["route_rule"], event["route_decision"]["rule_id"])
        self.assertEqual(
            event["authority_status"],
            event["decision_result"]["authority"]["status"],
        )
        self.assertEqual(
            event["freshness_result"],
            event["decision_result"]["lifecycle"],
        )
        self.assertEqual(event["snapshot_digest"], event["maintenance"]["snapshot_digest"])
        self.assertIn("ok", event["source_sync_status"])

    def test_post_write_keeps_decision_quadrant_authoritative(self):
        """Catches supplied context contradicting the recorded unified decision."""
        payload = self._fixture("Write")
        payload["tool_input"]["quadrant"] = "我的未知"
        self._write_file("00-Inbox/unprocessed/new.md")

        h.run_hook("post-write-processor.py", payload, self.env)

        _, value = self._state()
        event = value["events"][-1]
        self.assertEqual(event["quadrant"], event["decision_result"]["quadrant"])
        self.assertEqual(event["quadrant"], "共同未知")
        self.assertEqual(event["supplied_quadrant"], "我的未知")
        self.assertTrue(event["quadrant_mismatch"])
        self.assertIn("supplied_quadrant_mismatch", event["reason_codes"])

    def test_stop_summarizes_governance_events_without_mutating_state(self):
        bad = self._fixture("Write")
        bad["tool_input"]["content"] = VALID_NOTE.replace("okm: timeless\n", "")
        h.run_hook("pre-write-guard.py", bad, self.env)
        bypass_env = dict(self.env)
        bypass_env["OBSIDIAN_BYPASS_SKILL"] = "1"
        h.run_hook("pre-write-guard.py", self._fixture("Write"), bypass_env)
        state_path, value = self._state()
        value["events"].extend(
            [
                {"event": "governance_warned"},
                {"event": "applied", "manifest_id": "a" * 64},
            ]
        )
        with open(state_path, "w", encoding="utf-8") as handle:
            json.dump(value, handle, sort_keys=True)
        with open(state_path, "rb") as handle:
            before = hashlib.sha256(handle.read()).hexdigest()

        result = h.run_hook("stop-report.py", self._fixture("Stop"), self.env)

        with open(state_path, "rb") as handle:
            after = hashlib.sha256(handle.read()).hexdigest()
        self.assertEqual(after, before)
        lines = [line for line in result.stderr.splitlines() if line.startswith("{")]
        self.assertTrue(lines)
        line = lines[0]
        summary = json.loads(line)
        self.assertEqual(
            {key: summary[key] for key in ("applied_manifests", "blocked", "bypassed", "warned")},
            {"applied_manifests": 1, "blocked": 1, "bypassed": 1, "warned": 1},
        )
        self.assertIn("canonical_recall_coverage", summary)
        self.assertIn("stale_notes", summary)
        self.assertIn("orphan_links", summary)
        self.assertIn("conflict_pairs", summary)
        self.assertIn("unapplied_advisory_plans", summary)

    def test_hook_config_keeps_event_names_and_declares_capability_metadata(self):
        with open(os.path.join(h.PLUGIN_ROOT, "hooks", "hooks.json"), encoding="utf-8") as handle:
            configuration = json.load(handle)

        self.assertEqual(
            set(configuration["hooks"]),
            {"PreToolUse", "UserPromptSubmit", "PostToolUse", "Stop"},
        )
        entries = [entry for group in configuration["hooks"].values() for entry in group]
        governed = {
            "obsidian-suite:pre-skill-marker",
            "obsidian-suite:pre-write-guard",
            "obsidian-suite:post-write-processor",
            "obsidian-suite:stop-report",
        }
        for entry in entries:
            if entry.get("id") in governed:
                self.assertIn("capability_metadata", entry)
                metadata = entry["capability_metadata"]
                self.assertIn("capabilities", metadata)
                self.assertFalse(metadata.get("implicit_reorder", True))
                self.assertFalse(metadata.get("implicit_archive", True))


if __name__ == "__main__":
    unittest.main()
