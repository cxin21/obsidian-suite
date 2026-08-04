import copy
from datetime import date
import os
import sys
import unittest
from unittest import mock


ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
sys.path.insert(0, os.path.join(ROOT, "hooks", "lib"))

import governance
import policy
import validator
from tests.helpers import governed_note


class GovernanceTest(unittest.TestCase):
    def setUp(self):
        self.contract = policy.load_policy(
            os.path.join(ROOT, "docs", "vault-policy.yaml")
        )
        self.as_of = "2026-08-04"

    def test_evaluate_note_accepts_a_unique_canonical_project(self):
        """Catches a valid project note losing its one explainable canonical route."""
        result = governance.evaluate_note(
            "10-Projects/alpha/decision.md",
            governed_note(owner="alpha", kind="decision"),
            self.contract,
            as_of=self.as_of,
        )

        self.assertEqual(result["decision"], "accept")
        self.assertEqual(result["authority"]["status"], "canonical_candidate")
        self.assertEqual(result["route"]["rule_id"], "project-owner")

    def test_evaluate_note_routes_low_confidence_capture_to_review(self):
        """Catches uncertain Capture content being promoted to canonical authority."""
        result = governance.evaluate_note(
            "00-Inbox/candidate.md",
            governed_note(confidence="0.50"),
            self.contract,
            as_of=self.as_of,
        )

        self.assertEqual(result["decision"], "review")
        self.assertEqual(result["route"]["target"], "00-Inbox/pending_review")
        self.assertEqual(result["authority"]["status"], "temporary")

    def test_evaluate_note_blocks_equal_best_precedence_route_rules(self):
        """Catches equal-priority route ambiguity being guessed from list order."""
        contract = copy.deepcopy(self.contract)
        contract["routing"]["rules"].append(
            {
                "id": "duplicate-project-owner",
                "precedence": 100,
                "selector": "10-Projects/{owner}/",
                "target": "10-Projects/{owner}/{slug}.md",
            }
        )

        result = governance.evaluate_note(
            "10-Projects/alpha/decision.md",
            governed_note(owner="alpha"),
            contract,
            as_of=self.as_of,
        )

        self.assertEqual(result["decision"], "block")
        self.assertIn("route_rule_conflict", result["validation"]["hard_errors"])
        self.assertEqual(
            result["route"]["matched_rules"],
            ["duplicate-project-owner", "project-owner"],
        )

    def test_evaluate_note_uses_unique_best_precedence_with_full_provenance(self):
        """Catches a lower-priority overlap blocking an explicit unique winner."""
        contract = copy.deepcopy(self.contract)
        contract["routing"]["rules"].append(
            {
                "id": "project-shadow",
                "precedence": 30,
                "selector": "10-Projects/{owner}/",
                "target": "10-Projects/{owner}/{slug}.md",
            }
        )

        result = governance.evaluate_note(
            "10-Projects/alpha/decision.md",
            governed_note(owner="alpha"),
            contract,
            as_of=self.as_of,
        )

        self.assertEqual(result["decision"], "accept")
        self.assertEqual(result["route"]["rule_id"], "project-shadow")
        self.assertEqual(
            result["route"]["matched_rules"], ["project-shadow", "project-owner"]
        )

    def test_evaluate_note_blocks_unmapped_formal_path_without_provenance(self):
        """Catches an unmapped formal note becoming a canonical Inbox candidate."""
        result = governance.evaluate_note(
            "50-Unmapped/note.md",
            governed_note(),
            self.contract,
            as_of=self.as_of,
        )

        self.assertEqual(result["decision"], "block")
        self.assertEqual(result["route"]["status"], "pending_review")
        self.assertIsNone(result["route"]["rule_id"])
        self.assertIn("route_target_unresolved", result["validation"]["hard_errors"])
        self.assertEqual(result["authority"]["status"], "needs_repair")

    def test_evaluate_note_is_pure_and_does_not_open_vault_or_source_files(self):
        """Catches the central evaluator growing hidden filesystem side effects."""
        with mock.patch("builtins.open", side_effect=AssertionError("filesystem read")):
            first = governance.evaluate_note(
                "10-Projects/alpha/decision.md",
                governed_note(owner="alpha", kind="decision"),
                self.contract,
                as_of=self.as_of,
            )
            second = governance.evaluate_note(
                "10-Projects/alpha/decision.md",
                governed_note(owner="alpha", kind="decision"),
                self.contract,
                as_of=self.as_of,
            )

        self.assertEqual(first, second)

    def test_evaluate_note_reviews_only_matching_canonical_duplicate_candidates(self):
        """Catches title-only or archived matches becoming guessed duplicates."""
        existing_notes = [
            {
                "path": "10-Projects/alpha/existing.md",
                "title": "  Example   Note ",
                "owner": "ALPHA",
                "kind": "Knowledge",
                "status": "active",
                "content_sha256": "a" * 64,
            },
            {
                "path": "10-Projects/beta/existing.md",
                "title": "Example Note",
                "owner": "beta",
                "kind": "knowledge",
                "status": "active",
                "content_sha256": "b" * 64,
            },
            {
                "path": "10-Projects/alpha/archived.md",
                "title": "Example Note",
                "owner": "alpha",
                "kind": "knowledge",
                "status": "archived",
                "content_sha256": "c" * 64,
            },
        ]

        result = governance.evaluate_note(
            "10-Projects/alpha/new.md",
            governed_note(owner="alpha"),
            self.contract,
            existing_notes=existing_notes,
            as_of=self.as_of,
        )

        self.assertEqual(result["decision"], "review")
        self.assertIn("possible_duplicate", result["lifecycle"]["advisories"])
        self.assertEqual(
            [item["path"] for item in result["lifecycle"]["duplicate_candidates"]],
            ["10-Projects/alpha/existing.md"],
        )

    def test_evaluate_note_keeps_stale_notes_advisory_and_recallable(self):
        """Catches expiration being treated as corruption or an automatic refresh."""
        result = governance.evaluate_note(
            "10-Projects/alpha/old-decision.md",
            governed_note(
                owner="alpha",
                okm="dated",
                kind="decision",
                valid_until="2000-01-01",
            ),
            self.contract,
            as_of=self.as_of,
        )

        self.assertNotIn("stale_dated_note", result["validation"]["hard_errors"])
        self.assertIn("stale_dated_note", result["lifecycle"]["advisories"])
        self.assertTrue(result["lifecycle"]["readable"])
        self.assertTrue(result["lifecycle"]["recallable"])
        self.assertFalse(result["lifecycle"]["automatic_refresh"])

    def test_evaluate_note_blocks_project_owner_path_mismatch(self):
        """Catches the evaluator silently rerouting a contradictory project owner."""
        result = governance.evaluate_note(
            "10-Projects/alpha/decision.md",
            governed_note(owner="beta", kind="decision"),
            self.contract,
            as_of=self.as_of,
        )

        self.assertEqual(result["decision"], "block")
        self.assertIn("unknown_owner", result["validation"]["hard_errors"])

    def test_evaluate_note_is_stable_for_fixed_as_of_when_ambient_date_changes(self):
        """Catches the pure decision reading the process clock behind its arguments."""
        class BeforeExpiry(date):
            @classmethod
            def today(cls):
                return cls(2025, 1, 1)

        class AfterExpiry(date):
            @classmethod
            def today(cls):
                return cls(2027, 1, 1)

        content = governed_note(
            owner="alpha",
            okm="dated",
            kind="decision",
            valid_until="2026-01-01",
        )
        with mock.patch.object(validator, "date", BeforeExpiry):
            first = governance.evaluate_note(
                "10-Projects/alpha/decision.md",
                content,
                self.contract,
                as_of="2026-06-01",
            )
        with mock.patch.object(validator, "date", AfterExpiry):
            second = governance.evaluate_note(
                "10-Projects/alpha/decision.md",
                content,
                self.contract,
                as_of="2026-06-01",
            )

        self.assertEqual(first, second)
        self.assertEqual(first["as_of"], "2026-06-01")
        self.assertIn("stale_dated_note", first["lifecycle"]["advisories"])


if __name__ == "__main__":
    unittest.main()
