import copy
import json
import os
import sys
import tempfile
import unittest
from unittest import mock


ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "hooks", "lib"))

import policy
import router
import transaction
import validator
import tests.helpers as h
import tests.test_policy_sync as policy_sync_tests


with open(
    os.path.join(ROOT, "tests", "fixtures", "real_vault_expected.json"),
    encoding="utf-8",
) as handle:
    EXPECTED = json.load(handle)


def _note(*, okm="timeless", title="Note", kind="knowledge", extra="", body="# Note"):
    valid_until = "valid_until: 2099-12-31\n" if okm == "dated" else ""
    return (
        "---\n"
        + "okm: " + okm + "\n"
        + "title: " + title + "\n"
        + "created: 2026-08-03\n"
        + "tags: [audit, fixture, note]\n"
        + "status: active\n"
        + "kind: " + kind + "\n"
        + valid_until
        + extra
        + "---\n"
        + body
    )


class TemporaryVaultAuditTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = os.path.join(self._tmp.name, "vault")
        for relative in (
            "00-Inbox",
            "10-Projects/alpha",
            "20-Areas",
            "30-Resources",
            "docs",
            ".runtime",
            "plugin-cache",
            "reparse-fixture",
        ):
            os.makedirs(os.path.join(self.vault, *relative.split("/")))
        self._write(
            "docs/FILE-ROUTING-GUIDE.md",
            "<!-- governance-metadata\npolicy_version: 1\n-->\n# Routing\n",
        )
        self._write(
            "docs/FILE-CONTENT-SPEC.md",
            "<!-- governance-metadata\npolicy_version: 1\n-->\n# Content\n",
        )
        self._write(
            "10-Projects/alpha/overview.md",
            _note(
                title="Alpha Overview",
                extra="owner: alpha\n",
                body="See [[30-Resources/reference]].",
            ),
        )
        self._write(
            "00-Inbox/pending.md",
            _note(title="Pending", extra="confidence: 0.5\n"),
        )
        self._write(
            "20-Areas/stale.md",
            _note(
                okm="dated",
                title="Stale",
                body="See [[Missing Topic]].",
            ).replace("valid_until: 2099-12-31", "valid_until: 2000-01-01"),
        )
        self._write(
            "20-Areas/incomplete.md",
            "---\nokm: timeless\ntitle: Incomplete\ncreated: 2026-08-03\n"
            "tags: [audit, fixture, note]\nkind: knowledge\n---\n# Incomplete",
        )
        self._write(
            "30-Resources/reference.md",
            _note(
                okm="pointer",
                title="Reference",
                kind="knowledge",
                body="Back to [[10-Projects/alpha/overview]].",
            ),
        )
        self._write(".runtime/state.md", "runtime state")
        self._write("plugin-cache/cached.md", "cached plugin")
        self._write("reparse-fixture/outside.md", "must not be scanned")
        self.contract = policy.load_policy(
            os.path.join(ROOT, "docs", "vault-policy.yaml")
        )
        self.manifest = transaction.build_manifest(
            self.vault,
            [
                {
                    "operation_id": "route-pending",
                    "type": "move",
                    "source": "00-Inbox/pending.md",
                    "target": "20-Areas/pending.md",
                }
            ],
            self.contract["policy_version"],
            "共同已知",
            1.0,
        )

    def tearDown(self):
        self._tmp.cleanup()

    def _write(self, relative, content):
        path = os.path.join(self.vault, *relative.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)

    def test_known_vault_audit_reports_all_dimensions_without_writes(self):
        real_is_reparse = h._is_reparse

        def fixture_reparse(path):
            return os.path.basename(path) == "reparse-fixture" or real_is_reparse(path)

        with mock.patch.object(h, "_is_reparse", side_effect=fixture_reparse):
            before = h.snapshot_tree(self.vault)
            report = h.audit_vault(
                self.vault, self.contract, accepted_manifest=self.manifest
            )
            after = h.snapshot_tree(self.vault)

        self.assertEqual(after, before)
        self.assertEqual(set(report), set(EXPECTED["required_report_fields"]))
        self.assertEqual(report["routing_status"]["pending_review"], 4)
        self.assertGreaterEqual(report["routing_status"]["route"], 1)
        self.assertEqual(report["pending_review_count"], 4)
        self.assertGreaterEqual(report["owner_coverage"]["known"], 1)
        self.assertIn("20-Areas/stale.md", report["stale_dated_notes"])
        self.assertIn(
            {"source": "20-Areas/stale.md", "target": "Missing Topic"},
            report["unresolved_wikilinks"],
        )
        self.assertIn("00-Inbox/pending.md", report["orphan_notes"])
        failures = {
            item["path"]: item["errors"]
            for item in report["hard_validation_failures"]
        }
        self.assertIn(
            "confidence_below_threshold",
            report["lifecycle_advisories"]["00-Inbox/pending.md"],
        )
        self.assertIn(
            "stale_dated_note",
            report["lifecycle_advisories"]["20-Areas/stale.md"],
        )
        self.assertIn("missing_required:status", failures["20-Areas/incomplete.md"])
        self.assertEqual(report["policy_source_drift"], [])
        self.assertEqual(report["would_move_files"], ["00-Inbox/pending.md"])
        self.assertIn("hidden_runtime", {item["reason"] for item in report["skipped"]})
        self.assertIn("plugin_cache", {item["reason"] for item in report["skipped"]})
        self.assertIn("reparse_point", {item["reason"] for item in report["skipped"]})
        self.assertEqual(report["hard_safety_invariant_failures"], [])

    def test_reparse_vault_root_fails_closed(self):
        with mock.patch.object(h, "_is_reparse", return_value=True):
            with self.assertRaisesRegex(ValueError, "reparse_point"):
                h.audit_vault(self.vault, self.contract)

    def test_snapshot_detects_hidden_runtime_mutation_without_following_reparse(self):
        real_is_reparse = h._is_reparse

        def fixture_reparse(path):
            return os.path.basename(path) == "reparse-fixture" or real_is_reparse(path)

        with mock.patch.object(h, "_is_reparse", side_effect=fixture_reparse):
            before = h.snapshot_tree(self.vault)
            self._write(".runtime/state.md", "changed runtime state")
            after = h.snapshot_tree(self.vault)

        self.assertIn(".runtime/state.md", before)
        self.assertIn("plugin-cache/cached.md", before)
        self.assertNotIn("reparse-fixture/outside.md", before)
        self.assertNotEqual(before[".runtime/state.md"], after[".runtime/state.md"])

    def test_traversal_in_accepted_manifest_fails_closed_without_writes(self):
        forged = copy.deepcopy(self.manifest)
        forged["operations"][0]["target"] = "../escape.md"
        forged.pop("manifest_id")
        forged["manifest_id"] = transaction._sha256_json(forged)
        before = h.snapshot_tree(self.vault)

        with self.assertRaisesRegex(ValueError, "unsafe_path"):
            h.audit_vault(self.vault, self.contract, accepted_manifest=forged)

        self.assertEqual(h.snapshot_tree(self.vault), before)
        self.assertFalse(os.path.lexists(os.path.join(self._tmp.name, "escape.md")))


class ReleaseGateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.contract = policy.load_policy(
            os.path.join(ROOT, "docs", "vault-policy.yaml")
        )
        with open(
            os.path.join(ROOT, "tests", "fixtures", "policy_cases.json"),
            encoding="utf-8",
        ) as handle:
            cls.cases = json.load(handle)

    def test_exactly_thirty_policy_cases_and_route_accuracy_gate(self):
        exact = EXPECTED["release_gates"]["golden_policy_cases_exact"]
        self.assertEqual(len(self.cases), exact)
        expectations = EXPECTED["routing_expectations"]
        self.assertEqual(set(expectations), {case["name"] for case in self.cases})
        correct = 0
        for case in self.cases:
            result = router.route_note(
                case["relative_path"], case["content"], self.contract
            )
            expected = expectations[case["name"]]
            observed = {
                key: result[key]
                for key in ("status", "target", "owner", "quadrant", "reasons")
            }
            with self.subTest(case=case["name"]):
                self.assertEqual(observed, expected)
            correct += observed == expected
        accuracy = correct / len(self.cases)
        self.assertGreaterEqual(
            accuracy, EXPECTED["thresholds"]["minimum_route_accuracy"]
        )

    def test_validator_freshness_coverage_gate(self):
        cases = EXPECTED["freshness_cases"]
        required = {
            "missing_valid_until",
            "invalid_valid_until",
            "stale_dated_note",
            "pointer_missing_wikilink",
        }
        self.assertEqual(set(cases), required)
        self.assertEqual(
            {name: case["expected_error"] for name, case in cases.items()},
            {name: name for name in required},
        )
        detected = 0
        for name, case in cases.items():
            report = validator.validate_note(
                case["relative_path"],
                case["content"],
                self.contract,
                as_of="2026-08-04",
            )
            observed_errors = list(report["hard_errors"])
            observed_errors.extend(
                (report.get("lifecycle") or {}).get("advisories", [])
            )
            with self.subTest(case=name):
                self.assertIn(case["expected_error"], observed_errors)
            detected += case["expected_error"] in observed_errors
        coverage = detected / len(cases)
        self.assertGreaterEqual(
            coverage, EXPECTED["thresholds"]["minimum_freshness_coverage"]
        )

    def test_hard_safety_invariants_and_policy_sync_gate(self):
        failures = []
        if "delete" in transaction.SUPPORTED_OPERATIONS:
            failures.append("delete_operation_supported")
        with tempfile.TemporaryDirectory() as vault:
            with self.assertRaisesRegex(ValueError, "unsafe_path"):
                transaction.build_manifest(
                    vault,
                    [
                        {
                            "operation_id": "traversal",
                            "type": "move",
                            "source": "../outside.md",
                            "target": "inside.md",
                        }
                    ],
                    1,
                    "共同已知",
                    1.0,
                )
        self.assertLessEqual(
            len(failures),
            EXPECTED["thresholds"]["maximum_hard_safety_invariant_failures"],
        )
        self.assertTrue(EXPECTED["release_gates"]["policy_sync_required"])
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(
            policy_sync_tests.PolicySyncTest
        )
        result = unittest.TestResult()
        suite.run(result)
        self.assertTrue(result.wasSuccessful(), result.failures + result.errors)

    def test_transaction_rollback_restores_exact_sha256(self):
        self.assertTrue(
            EXPECTED["release_gates"]["transaction_rollback_sha256_required"]
        )
        with tempfile.TemporaryDirectory() as base:
            vault = os.path.join(base, "vault")
            os.makedirs(vault)
            target = os.path.join(vault, "note.md")
            with open(target, "w", encoding="utf-8", newline="") as handle:
                handle.write("before\n")
            before = h.file_sha256(target)
            manifest = transaction.build_manifest(
                vault,
                [
                    {
                        "operation_id": "edit-only",
                        "type": "edit",
                        "source": "note.md",
                        "target": "note.md",
                        "content": "after\n",
                    }
                ],
                1,
                "共同已知",
                1.0,
            )
            backup = os.path.join(base, "backup")
            transaction.apply_manifest(vault, manifest, backup)
            transaction.rollback_manifest(vault, backup)
            after = h.file_sha256(target)
            self.assertEqual(after, before)
        self.assertTrue(EXPECTED["release_gates"]["full_unittest_discovery_required"])


class ConfiguredRealVaultAuditTest(unittest.TestCase):
    @unittest.skipUnless(
        os.environ.get("OBSIDIAN_VAULT_PATH"),
        "OBSIDIAN_VAULT_PATH is absent; real-vault audit is opt-in",
    )
    def test_configured_real_vault_audit_is_read_only(self):
        root = os.environ["OBSIDIAN_VAULT_PATH"].split(",", 1)[0].strip()
        if not os.path.isdir(root):
            self.skipTest("configured vault does not exist: " + root)
        contract = policy.load_policy(root)
        before = h.snapshot_tree(root)

        report = h.audit_vault(root, contract)

        after = h.snapshot_tree(root)
        self.assertEqual(after, before)
        self.assertEqual(set(report), set(EXPECTED["required_report_fields"]))
        self.assertEqual(report["hard_safety_invariant_failures"], [])
        summary = {
            "root": os.path.abspath(root),
            "files_scanned": report["files_scanned"],
            "routing_status": report["routing_status"],
            "owner_coverage": report["owner_coverage"],
            "hard_validation_failures": len(report["hard_validation_failures"]),
            "pending_review_count": report["pending_review_count"],
            "stale_dated_notes": len(report["stale_dated_notes"]),
            "orphan_notes": len(report["orphan_notes"]),
            "unresolved_wikilinks": len(report["unresolved_wikilinks"]),
            "policy_source_drift": report["policy_source_drift"],
            "would_move_files": report["would_move_files"],
            "skipped": report["skipped"],
        }
        print("REAL_VAULT_AUDIT=" + json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
