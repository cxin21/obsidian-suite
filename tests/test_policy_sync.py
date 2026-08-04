import inspect
import json
import os
import re
import sys
import unittest


ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "hooks", "lib"))

import transaction
import validator


DOC_PATHS = {
    "readme": os.path.join(ROOT, "README.md"),
    "writing": os.path.join(ROOT, "skills", "writing", "SKILL.md"),
    "lifecycle": os.path.join(ROOT, "skills", "lifecycle", "SKILL.md"),
    "link": os.path.join(ROOT, "skills", "link", "SKILL.md"),
}


class PolicySyncTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs = {}
        for name, path in DOC_PATHS.items():
            with open(path, encoding="utf-8") as handle:
                cls.docs[name] = handle.read()
        cls.all_docs = "\n".join(cls.docs.values())
        with open(os.path.join(ROOT, "docs", "vault-policy.yaml"), encoding="utf-8") as handle:
            cls.policy = json.load(handle)

    def assertContainsAll(self, content, values):
        for value in values:
            with self.subTest(value=value):
                self.assertIn(value, content)

    def test_policy_location_version_and_real_vault_sources_are_explicit(self):
        readme = self.docs["readme"]
        self.assertContainsAll(
            readme,
            [
                "docs/vault-policy.yaml",
                "policy_version: 1",
                "<vault>/docs/FILE-ROUTING-GUIDE.md",
                "<vault>/docs/FILE-CONTENT-SPEC.md",
                "human-readable source of truth",
                "machine-readable execution projection",
                "configured vault",
            ],
        )
        self.assertNotIn("D:/ObsidianWorkSpace", readme)
        self.assertEqual(self.policy["policy_version"], 1)
        self.assertEqual(
            self.policy["source_documents"],
            ["docs/FILE-ROUTING-GUIDE.md", "docs/FILE-CONTENT-SPEC.md"],
        )

    def test_policy_projection_defines_explicit_routing_rules_for_downstream_callers(self):
        self.assertEqual(
            [rule["id"] for rule in self.policy["routing"]["rules"]],
            [
                "project-owner",
                "area-root",
                "resource-root",
                "pending-review",
                "docs-exception",
                "archive-exception",
            ],
        )
        self.assertEqual(
            [rule["precedence"] for rule in self.policy["routing"]["rules"]],
            [100, 200, 300, 400, 500, 600],
        )

    def test_okm_cross_field_hard_advisory_and_quadrant_contracts_are_documented(self):
        self.assertContainsAll(
            self.all_docs,
            [
                "okm: timeless | dated | pointer",
                "okm=dated -> valid_until",
                "okm=pointer -> body wikilink",
                "status=archived -> 40-Archive/",
                "kind=plan -> 40-Archive/plans/ or .superpowers/",
                "hard constraints block",
                "advisory by default",
                "共同已知",
                "我的未知",
                "你的未知",
                "共同未知",
                "event and manifest metadata",
                "not note frontmatter",
            ],
        )

    def test_documented_schema_rules_match_executable_validator_semantics(self):
        dated = "---\nokm: dated\ntitle: Dated Knowledge\ncreated: 2026-08-03\ntags: [one, two, three]\nstatus: active\nkind: knowledge\n---\n# Note"
        pointer = "---\nokm: pointer\ntitle: Pointer Knowledge\ncreated: 2026-08-03\ntags: [one, two, three]\nstatus: active\nkind: knowledge\n---\nNo link."
        incomplete = "---\nokm: timeless\nkind: knowledge\n---\n# Incomplete"

        dated_result = validator.validate_note(
            "00-Inbox/dated.md", dated, self.policy
        )
        pointer_result = validator.validate_note(
            "30-Resources/pointer.md", pointer, self.policy
        )
        incomplete_result = validator.validate_note(
            "00-Inbox/incomplete.md", incomplete, self.policy
        )

        self.assertIn("missing_valid_until", dated_result["hard_errors"])
        self.assertIn("pointer_missing_wikilink", pointer_result["hard_errors"])
        for field in ("title", "created", "tags", "status"):
            self.assertIn(
                "missing_required:" + field, incomplete_result["hard_errors"]
            )

    def test_all_capability_and_manifest_acceptance_commands_are_documented(self):
        self.assertContainsAll(
            self.all_docs,
            [
                "mark.py drop --capability writing",
                "mark.py accept --capability lifecycle --manifest-file MANIFEST.json",
                "mark.py drop --capability lifecycle --manifest MANIFEST_ID",
                "mark.py accept --capability link --manifest-file MANIFEST.json",
                "mark.py drop --capability link --manifest MANIFEST_ID",
                "mark.py accept --capability rollback --manifest-file MANIFEST.json",
                "mark.py drop --capability rollback --manifest MANIFEST_ID",
                "accept_manifest(manifest, capability)",
                "drop_capability(capability, manifest_id, allowed_targets)",
                "has_capability(capability, target, operation)",
            ],
        )

    def test_transaction_backup_verify_rollback_and_destructive_boundaries_are_explicit(self):
        self.assertContainsAll(
            self.all_docs,
            [
                "build_manifest",
                "apply_manifest",
                "verify_manifest",
                "rollback_manifest",
                "pre-image SHA-256",
                "post-image SHA-256",
                "backup",
                "no direct maintenance writes",
                "delete is unsupported",
                "no implicit reorder",
                "no implicit archive",
                "unexpected drift",
            ],
        )

    def test_rollback_low_level_api_does_not_overclaim_capability_enforcement(self):
        self.assertContainsAll(
            self.all_docs,
            [
                "rollback_manifest is a low-level transaction API",
                "does not consume rollback capability",
                "host adapter",
                "must not be called directly",
            ],
        )
        signature = inspect.signature(transaction.rollback_manifest)
        self.assertEqual(list(signature.parameters), ["root", "backup_root"])
        source = inspect.getsource(transaction.rollback_manifest)
        for state_api in ("accept_manifest", "drop_capability", "has_capability"):
            with self.subTest(state_api=state_api):
                self.assertNotIn(state_api, source)

    def test_failure_recovery_and_bypass_are_auditable_and_fail_closed(self):
        self.assertContainsAll(
            self.all_docs,
            [
                "OBSIDIAN_BYPASS_SKILL=1",
                "reason, actor, target, and timestamp",
                "bypass logging fails -> deny",
                "reissue the capability",
                "never delete an uncertain claim file",
                "rollback refuses unexpected drift",
            ],
        )

    def test_each_skill_uses_its_scoped_workflow(self):
        self.assertContainsAll(
            self.docs["writing"],
            [
                "mark.py drop --capability writing",
                "one-shot",
                "00-Inbox",
                "legacy Inbox-only compatibility",
            ],
        )
        self.assertContainsAll(
            self.docs["lifecycle"],
            [
                "mark.py accept --capability lifecycle --manifest-file MANIFEST.json",
                "mark.py drop --capability lifecycle --manifest MANIFEST_ID",
                "no direct maintenance writes",
                "rollback",
            ],
        )
        self.assertContainsAll(
            self.docs["link"],
            [
                "advisory by default",
                "mark.py accept --capability link --manifest-file MANIFEST.json",
                "mark.py drop --capability link --manifest MANIFEST_ID",
                "no direct maintenance writes",
            ],
        )

    def test_broad_ttl_window_is_not_documented_as_primary_authorization(self):
        forbidden = (
            r"TTL\s*(?:默认|default)\s*5",
            r"marker\s*有效秒数",
            r"TTL\s*5min",
            r"TTL\s*时间窗",
        )
        for pattern in forbidden:
            with self.subTest(pattern=pattern):
                self.assertIsNone(re.search(pattern, self.all_docs, flags=re.IGNORECASE))
        self.assertContainsAll(
            self.all_docs,
            [
                "capability-scoped one-shot",
                "there is no global TTL authorization",
            ],
        )


if __name__ == "__main__":
    unittest.main()
