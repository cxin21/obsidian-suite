import json
import os
import sys
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
sys.path.insert(0, os.path.join(ROOT, "hooks", "lib"))

import policy
import validator


class ValidatorTest(unittest.TestCase):
    def setUp(self):
        self.contract = policy.load_policy(os.path.join(ROOT, "docs", "vault-policy.yaml"))
        with open(os.path.join(ROOT, "tests", "fixtures", "policy_cases.json"), encoding="utf-8") as handle:
            self.cases = json.load(handle)

    def test_golden_cases_report_their_declared_hard_errors(self):
        """Catches a governance rule disappearing from the executable fixture."""
        lifecycle_cases = {
            "confidence_below_threshold",
            "orphan_link",
            "stale_dated_note",
            "supersedes_missing_target",
            "conflict_pair",
            "duplicate_canonical_title",
            "invalid_backlink_target",
        }
        for case in self.cases:
            with self.subTest(case=case["name"]):
                result = validator.validate_note(
                    case["relative_path"], case["content"], self.contract,
                    as_of="2026-08-04",
                )
                if case["expected_status"] == "valid":
                    self.assertEqual(result["hard_errors"], [])
                elif case["name"] == "duplicate_canonical_title":
                    self.assertNotIn(
                        "duplicate_canonical_title", result["hard_errors"]
                    )
                    self.assertNotIn(
                        "duplicate_canonical_title",
                        result["lifecycle"]["advisories"],
                    )
                elif case["name"] in lifecycle_cases:
                    for advisory in case["expected_errors"]:
                        self.assertNotIn(advisory, result["hard_errors"])
                        self.assertIn(advisory, result["lifecycle"]["advisories"])
                else:
                    for error in case["expected_errors"]:
                        self.assertIn(error, result["hard_errors"])

    def test_stale_and_conflict_evidence_are_lifecycle_advisories(self):
        """Catches readable historical evidence becoming a structural write failure."""
        stale = "---\nokm: dated\ntitle: Old Decision\ncreated: 2020-01-01\ntags: [one, two, three]\nstatus: active\nkind: decision\nvalid_until: 2020-02-01\n---\n# Old"
        conflicted = stale.replace(
            "valid_until: 2020-02-01", "valid_until: 2099-02-01\nconflicts_with: '[[Other]]'"
        )

        stale_result = validator.validate_note(
            "20-Areas/history/old.md", stale, self.contract, as_of="2026-08-04"
        )
        conflict_result = validator.validate_note(
            "20-Areas/history/conflict.md", conflicted, self.contract, as_of="2026-08-04"
        )

        self.assertEqual(stale_result["hard_errors"], [])
        self.assertEqual(stale_result["lifecycle"]["status"], "stale")
        self.assertIn("stale_dated_note", stale_result["lifecycle"]["advisories"])
        self.assertEqual(conflict_result["hard_errors"], [])
        self.assertEqual(conflict_result["lifecycle"]["status"], "conflicted")
        self.assertIn("conflict_pair", conflict_result["lifecycle"]["advisories"])

    def test_explicit_as_of_controls_staleness_without_ambient_clock(self):
        """Catches freshness classification ignoring the supplied evaluation date."""
        content = "---\nokm: dated\ntitle: Decision\ncreated: 2020-01-01\ntags: [one, two, three]\nstatus: active\nkind: decision\nvalid_until: 2026-01-01\n---\n# Decision"

        current = validator.validate_note(
            "20-Areas/history/decision.md", content, self.contract, as_of="2025-01-01"
        )
        stale = validator.validate_note(
            "20-Areas/history/decision.md", content, self.contract, as_of="2027-01-01"
        )

        self.assertNotIn("stale_dated_note", current["lifecycle"]["advisories"])
        self.assertIn("stale_dated_note", stale["lifecycle"]["advisories"])

    def test_title_sentinel_never_declares_a_duplicate_without_candidates(self):
        """Catches duplicate authority being inferred from a hard-coded title."""
        content = "---\nokm: timeless\ntitle: Existing Title\ncreated: 2026-08-03\ntags: [one, two, three]\nstatus: active\nkind: knowledge\n---\n# Note"

        result = validator.validate_note(
            "20-Areas/history/existing.md", content, self.contract
        )

        self.assertNotIn("duplicate_canonical_title", result["hard_errors"])
        self.assertNotIn(
            "duplicate_canonical_title", result["lifecycle"]["advisories"]
        )

    def test_accepts_crlf_and_chinese_title(self):
        """Catches frontmatter parsing that corrupts valid Windows Chinese notes."""
        content = "---\r\nokm: timeless\r\ntitle: 中文知识卡\r\ncreated: 2026-08-03\r\ntags: [中文, 测试, 知识]\r\nstatus: active\r\nkind: knowledge\r\n---\r\n# 内容"
        result = validator.validate_note("20-Areas/语言/卡片.md", content, self.contract)
        self.assertEqual(result["hard_errors"], [])

    def test_rejects_missing_or_unclosed_frontmatter(self):
        """Catches content without a complete frontmatter delimiter pair being accepted."""
        for content in ("# no frontmatter", "---\nokm: timeless\ntitle: Broken"):
            with self.subTest(content=content):
                result = validator.validate_note("20-Areas/broken.md", content, self.contract)
                self.assertIn("malformed_frontmatter", result["hard_errors"])

    def test_dated_valid_until_must_be_a_real_iso_date(self):
        """Catches dated notes using an unusable freshness date."""
        content = "---\nokm: dated\ntitle: 决策\ncreated: 2026-08-03\ntags: [one, two, three]\nstatus: active\nkind: decision\nvalid_until: 2026-99-99\n---\n# Note"
        result = validator.validate_note("20-Areas/decision.md", content, self.contract)
        self.assertIn("invalid_valid_until", result["hard_errors"])

    def test_created_requires_exact_calendar_date_format(self):
        """Catches compact ISO dates that date.fromisoformat otherwise accepts."""
        content = "---\nokm: timeless\ntitle: Compact Date\ncreated: 20260803\ntags: [one, two, three]\nstatus: active\nkind: knowledge\n---\n# Note"

        result = validator.validate_note("20-Areas/compact-date.md", content, self.contract)

        self.assertIn("invalid_created", result["hard_errors"])

    def test_valid_until_requires_exact_calendar_date_format(self):
        """Catches ISO week dates that date.fromisoformat otherwise accepts."""
        content = "---\nokm: dated\ntitle: Week Date\ncreated: 2026-08-03\ntags: [one, two, three]\nstatus: active\nkind: knowledge\nvalid_until: 2026-W32-1\n---\n# Note"

        result = validator.validate_note("20-Areas/week-date.md", content, self.contract)

        self.assertIn("invalid_valid_until", result["hard_errors"])

    def test_okm_dated_requires_valid_until_regardless_of_kind(self):
        """Catches the executable projection weakening the vault's okm cross-field rule."""
        content = "---\nokm: dated\ntitle: Dated Knowledge\ncreated: 2026-08-03\ntags: [one, two, three]\nstatus: active\nkind: knowledge\n---\n# Note"

        result = validator.validate_note("00-Inbox/capture.md", content, self.contract)

        self.assertIn("missing_valid_until", result["hard_errors"])

    def test_okm_pointer_requires_body_wikilink_regardless_of_kind(self):
        """Catches the executable projection binding pointer behavior to kind instead of okm."""
        content = "---\nokm: pointer\ntitle: Pointer Knowledge\ncreated: 2026-08-03\ntags: [one, two, three]\nstatus: active\nkind: knowledge\n---\nNo link."

        result = validator.validate_note("30-Resources/pointer.md", content, self.contract)

        self.assertIn("pointer_missing_wikilink", result["hard_errors"])

    def test_rejects_invalid_archive_class(self):
        """Catches an archival classification outside the policy enum."""
        content = "---\nokm: timeless\ntitle: Archive\ncreated: 2026-08-03\ntags: [one, two, three]\nstatus: active\nkind: knowledge\narchive_class: permanent\n---\n# Note"
        result = validator.validate_note("20-Areas/archive.md", content, self.contract)
        self.assertIn("invalid_archive_class", result["hard_errors"])

    def test_rejects_missing_and_raw_supersession_links(self):
        """Catches lifecycle fields that are empty or not a single Wikilink."""
        base = "---\nokm: dated\ntitle: Decision\ncreated: 2026-08-03\ntags: [one, two, three]\nstatus: active\nkind: decision\nvalid_until: 2026-09-01\n{}\n---\n# Note"
        expected = {
            "supersedes:": "missing_supersedes_link",
            "supersedes: Old Decision": "invalid_supersedes_link",
            "supersedes: '[[   ]]'": "invalid_supersedes_link",
            "superseded_by:": "missing_superseded_by_link",
            "superseded_by: New Decision": "invalid_superseded_by_link",
            "superseded_by: '[[	]]'": "invalid_superseded_by_link",
        }
        for field, error in expected.items():
            with self.subTest(field=field):
                result = validator.validate_note("20-Areas/decision.md", base.format(field), self.contract)
                self.assertIn(error, result["hard_errors"])
