import json
import os
import sys
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
sys.path.insert(0, os.path.join(ROOT, "hooks", "lib"))

import policy
import router


def note(extra=""):
    return "---\nokm: timeless\ntitle: Alpha\ncreated: 2026-08-03\ntags: [one, two, three]\nstatus: active\nkind: knowledge\n" + extra + "---\n# Note"


class RouterTest(unittest.TestCase):
    def setUp(self):
        self.contract = policy.load_policy(os.path.join(ROOT, "docs", "vault-policy.yaml"))
        with open(os.path.join(ROOT, "tests", "fixtures", "policy_cases.json"), encoding="utf-8") as handle:
            self.cases = json.load(handle)

    def test_project_path_recommends_its_existing_owner_without_mutation(self):
        """Catches router losing a clear project destination or changing note content."""
        content = note()
        result = router.route_note("10-Projects/alpha/overview.md", content, self.contract)
        self.assertEqual(result["status"], "route")
        self.assertEqual(result["target"], "10-Projects/alpha")
        self.assertEqual(result["owner"], "alpha")
        self.assertEqual(result["rule_id"], "project-owner")
        self.assertEqual(result["matched_rules"], ["project-owner"])
        self.assertGreaterEqual(result["confidence"], 0.7)
        self.assertEqual(content, note())

    def test_unknown_or_low_confidence_note_recommends_review_without_move(self):
        """Catches uncertain routing escaping the policy review queue."""
        result = router.route_note("00-Inbox/candidate.md", note("confidence: 0.5\n"), self.contract)
        self.assertEqual(result["status"], "pending_review")
        self.assertEqual(result["target"], "00-Inbox/pending_review")
        self.assertEqual(result["owner"], "unknown")
        self.assertLess(result["confidence"], 0.7)
        self.assertEqual(result["quadrant"], "共同未知")

    def test_distinct_precedence_matches_choose_the_unique_best_rule(self):
        """Catches explicit precedence being ignored for overlapping valid rules."""
        self.contract["routing"]["rules"].append(
            {
                "id": "project-shadow",
                "precedence": 30,
                "selector": "10-Projects/{owner}/",
                "target": "10-Projects/{owner}/{slug}.md",
            }
        )
        self.assertEqual(policy.validate_policy(self.contract), [])

        result = router.route_note(
            "10-Projects/alpha/overview.md", note(), self.contract
        )

        self.assertEqual(result["status"], "route")
        self.assertEqual(result["rule_id"], "project-shadow")
        self.assertEqual(
            result["matched_rules"], ["project-shadow", "project-owner"]
        )

    def test_equal_best_precedence_matches_return_a_conflict(self):
        """Catches same-level ambiguity being resolved by list order."""
        self.contract["routing"]["rules"].append(
            {
                "id": "project-tie",
                "precedence": 100,
                "selector": "10-Projects/{owner}/",
                "target": "10-Projects/{owner}/{slug}.md",
            }
        )

        result = router.route_note(
            "10-Projects/alpha/overview.md", note(), self.contract
        )

        self.assertEqual(result["status"], "conflict")
        self.assertIsNone(result["rule_id"])
        self.assertEqual(result["matched_rules"], ["project-owner", "project-tie"])
        self.assertIn("route_rule_conflict", result["reasons"])

    def test_unmapped_formal_path_returns_evidence_bearing_pending_review(self):
        """Catches no-match formal paths being fabricated as canonical Inbox routes."""
        result = router.route_note(
            "50-Unmapped/note.md", note("confidence: 0.1\n"), self.contract
        )

        self.assertEqual(result["status"], "pending_review")
        self.assertEqual(result["target"], self.contract["routing"]["pending_review"])
        self.assertIsNone(result["rule_id"])
        self.assertEqual(result["matched_rules"], [])
        self.assertIn("route_target_unresolved", result["reasons"])
        self.assertIn("confidence below threshold", result["reasons"])

    def test_low_confidence_project_recommends_pending_review(self):
        """Catches project-path routing bypassing the confidence safety threshold."""
        result = router.route_note("10-Projects/alpha/overview.md", note("confidence: 0.1\n"), self.contract)
        self.assertEqual(result["status"], "pending_review")
        self.assertEqual(result["target"], self.contract["routing"]["pending_review"])

    def test_golden_cases_return_the_stable_recommendation_contract(self):
        """Catches a fixture scenario escaping the router's explicit outcome contract."""
        allowed = {"route", "pending_review", "exempt"}
        required_keys = {
            "status", "target", "owner", "confidence", "reasons", "quadrant",
            "rule_id", "matched_rules",
        }
        exception_names = {"valid_docs_exception", "valid_moc_exception", "valid_template_exception"}
        unresolved_names = {
            "missing_okm", "invalid_enum", "title_over_limit", "tags_below_min",
            "tags_above_max", "invalid_date", "dated_without_valid_until",
            "pointer_without_wikilink", "operational_outside_exception",
            "malformed_frontmatter", "path_traversal", "archive_outside_archive_root",
            "orphan_link", "stale_dated_note", "supersedes_missing_target",
            "conflict_pair", "duplicate_canonical_title", "invalid_backlink_target",
        }
        for case in self.cases:
            with self.subTest(case=case["name"]):
                result = router.route_note(case["relative_path"], case["content"], self.contract)
                self.assertEqual(set(result), required_keys)
                self.assertIn(result["status"], allowed)
                self.assertIsInstance(result["reasons"], list)
                self.assertIsInstance(result["confidence"], float)
                if case["name"] in exception_names:
                    self.assertEqual(result["status"], "exempt")
                    self.assertIsNone(result["target"])
                elif case["name"] in {"valid_inbox_capture", "confidence_below_threshold"}:
                    self.assertEqual(result["status"], "pending_review")
                    self.assertEqual(result["target"], self.contract["routing"]["pending_review"])
                elif case["name"] in unresolved_names:
                    self.assertEqual(result["status"], "pending_review")
                    self.assertEqual(result["target"], self.contract["routing"]["pending_review"])
                    self.assertIn("route_target_unresolved", result["reasons"])
                else:
                    self.assertEqual(result["status"], "route")
