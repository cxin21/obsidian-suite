import hashlib
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "hooks", "lib"))

import freshness
import recall


class FreshnessTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = self._tmp.name
        self._write_note("20-Areas/current.md", "Current", "decision", "2026-12-31")
        self._write_note("20-Areas/review.md", "Review", "plan", "2026-08-24")
        self._write_note("20-Areas/urgent.md", "Urgent", "decision", "2026-08-11")
        self._write_note("20-Areas/stale.md", "Stale", "decision", "2026-08-06")
        self._write_note("20-Areas/invalid.md", "Invalid", "decision", "not-a-date")
        self._write_note("20-Areas/timeless.md", "Timeless", "knowledge", None)
        self._write_note(
            "20-Areas/review-marked.md",
            "Review Marked",
            "knowledge",
            None,
            extra="review: true\n",
        )
        self._write_note("docs/exempt.md", "Exempt", "knowledge", None)
        self._write_note(
            "20-Areas/conflict-a.md",
            "Conflict A",
            "knowledge",
            None,
            extra="conflicts_with: [[20-Areas/conflict-b]]\n",
        )
        self._write_note("20-Areas/conflict-b.md", "Conflict B", "knowledge", None)
        self._write_note(
            "20-Areas/same-title-a.md",
            "Same Title",
            "decision",
            "2026-09-01",
        )
        self._write_note(
            "20-Areas/same-title-b.md",
            "Same Title",
            "decision",
            "2026-08-06",
        )
        self._write_note(
            "20-Projects/new.md",
            "New Decision",
            "decision",
            "2026-12-31",
        )
        self._write_note(
            "40-Archive/old.md",
            "Old Decision",
            "decision",
            "2025-01-01",
            status="active",
        )

    def tearDown(self):
        self._tmp.cleanup()

    def _write_note(self, relative, title, kind, valid_until, extra="", status="active"):
        path = os.path.join(self.vault, *relative.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        dated = "okm: dated\nvalid_until: %s\n" % valid_until if valid_until else "okm: timeless\n"
        content = (
            "---\n"
            "title: %s\ncreated: 2026-08-03\ntags: [one, two, three]\n"
            "status: %s\nkind: %s\n%s%s---\n# %s\n"
            % (title, status, kind, dated, extra, title)
        )
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(content)

    def _digest(self):
        digest = hashlib.sha256()
        for root, _, files in os.walk(self.vault):
            for name in sorted(files):
                path = os.path.join(root, name)
                digest.update(os.path.relpath(path, self.vault).encode("utf-8"))
                with open(path, "rb") as handle:
                    digest.update(handle.read())
        return digest.hexdigest()

    def test_fixed_date_windows_and_special_statuses(self):
        report = freshness.scan_freshness(self.vault, "2026-08-04")
        statuses = {item["path"]: item["status"] for item in report["items"]}
        self.assertEqual(statuses["20-Areas/current.md"], "current")
        self.assertEqual(statuses["20-Areas/review.md"], "review")
        self.assertEqual(statuses["20-Areas/urgent.md"], "urgent")
        self.assertEqual(statuses["20-Areas/stale.md"], "stale")
        self.assertEqual(statuses["20-Areas/invalid.md"], "invalid")
        self.assertEqual(statuses["20-Areas/timeless.md"], "timeless")
        self.assertEqual(statuses["20-Areas/review-marked.md"], "review")
        self.assertEqual(statuses["docs/exempt.md"], "exempt")
        self.assertEqual(statuses["20-Areas/stale.md"], "stale")
        self.assertEqual(report, freshness.scan_freshness(self.vault, "2026-08-04"))

    def test_conflicts_include_both_paths_and_evidence(self):
        conflicts = freshness.find_conflicts(self.vault)
        pairs = {tuple(item["paths"]): item for item in conflicts}
        explicit = pairs[("20-Areas/conflict-a.md", "20-Areas/conflict-b.md")]
        self.assertIn("explicit conflicts_with", explicit["reasons"])
        self.assertIn("contradictory valid_until", pairs[("20-Areas/same-title-a.md", "20-Areas/same-title-b.md")]["reasons"])
        self.assertEqual(explicit["source"], "20-Areas/conflict-a.md")
        self.assertEqual(explicit["target"], "20-Areas/conflict-b.md")

    def test_supplied_snapshot_result_avoids_second_vault_scan(self):
        snapshot = recall.build_vault_snapshot(self.vault)
        result = SimpleNamespace(
            status="complete",
            notes=snapshot["notes"],
            indexes=tuple(snapshot["indexes"]),
            mocs=tuple(snapshot["mocs"]),
            malformed=tuple(snapshot["malformed"]),
            snapshot_digest=snapshot["snapshot_digest"],
            policy_status=snapshot["policy_status"],
        )
        with mock.patch.object(
            freshness.recall,
            "build_vault_snapshot",
            side_effect=AssertionError("must reuse supplied snapshot"),
        ):
            report = freshness.scan_freshness(
                self.vault,
                "2026-08-04",
                snapshot_result=result,
                policy_status=snapshot["policy_status"],
            )
            conflicts = freshness.find_conflicts(
                self.vault,
                snapshot_result=result,
                policy_status=snapshot["policy_status"],
            )

        self.assertEqual(report["snapshot_digest"], snapshot["snapshot_digest"])
        self.assertTrue(conflicts)

    def test_supersedes_plan_is_reversible_and_read_only(self):
        before = self._digest()
        first = freshness.build_supersedes_plan(
            self.vault, "20-Projects/new.md", "40-Archive/old.md"
        )
        second = freshness.build_supersedes_plan(
            self.vault, "20-Projects/new.md", "40-Archive/old.md"
        )
        self.assertEqual(before, self._digest())
        self.assertEqual(first, second)
        self.assertTrue(first["reversible"])
        self.assertEqual(len(first["operations"]), 2)
        contents = [operation["content"] for operation in first["operations"]]
        self.assertTrue(any("supersedes: [[40-Archive/old]]" in content for content in contents))
        self.assertTrue(any("superseded_by: [[20-Projects/new]]" in content for content in contents))
        self.assertFalse(any("status: archived" in content for content in contents))


if __name__ == "__main__":
    unittest.main()
