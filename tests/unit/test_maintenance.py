import copy
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "hooks", "lib"))

import maintenance


def note(path, *, freshness="timeless", validation="valid", route="route", authority="canonical_candidate", reasons=None):
    return {
        "path": path,
        "title": os.path.basename(path),
        "kind": "knowledge",
        "owner": "alpha",
        "status": "active",
        "okm": "dated" if freshness == "stale" else "timeless",
        "valid_until": "2020-01-01" if freshness == "stale" else "",
        "freshness_status": freshness,
        "validation_status": validation,
        "route_status": route,
        "authority_status": authority,
        "reason_codes": list(reasons or []),
        "content_sha256": "a" * 64,
        "frontmatter": {"created": "2026-08-04"},
        "source_layer": "note",
    }


class MaintenanceDigestTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = self._tmp.name
        self.snapshot = {
            "root": self.vault,
            "notes": {
                "10-Projects/alpha/invalid.md": note(
                    "10-Projects/alpha/invalid.md",
                    validation="invalid",
                    reasons=["missing_required:title"],
                ),
                "20-Areas/stale.md": note("20-Areas/stale.md", freshness="stale"),
                "20-Areas/orphan.md": note(
                    "20-Areas/orphan.md", reasons=["orphan_link"]
                ),
                "20-Areas/duplicate.md": note(
                    "20-Areas/duplicate.md", reasons=["possible_duplicate"]
                ),
                "20-Areas/low-confidence.md": note(
                    "20-Areas/low-confidence.md",
                    route="pending_review",
                    authority="temporary",
                    reasons=["confidence_below_threshold"],
                ),
            },
            "policy_status": {
                "ok": False,
                "policy_version": 1,
                "policy_digest": "b" * 64,
                "errors": ["source_policy_version_drift:docs/FILE-CONTENT-SPEC.md"],
                "warnings": [],
                "read_only": True,
            },
            "snapshot_digest": "c" * 64,
        }

    def tearDown(self):
        self._tmp.cleanup()

    def test_digest_prioritizes_conflicts_and_is_read_only(self):
        conflicts = [
            {
                "paths": ["20-Areas/conflict-a.md", "20-Areas/conflict-b.md"],
                "reasons": ["explicit conflicts_with"],
                "evidence": [{"field": "conflicts_with"}],
            }
        ]
        links = [{"target": "20-Areas/orphan.md", "reasons": ["shared owner"], "kind": "knowledge"}]
        with mock.patch.object(maintenance.recall, "build_vault_snapshot", return_value=copy.deepcopy(self.snapshot)), \
             mock.patch.object(maintenance.freshness, "find_conflicts", return_value=conflicts), \
             mock.patch.object(maintenance.linker, "suggest_links", return_value=links), \
             mock.patch.object(maintenance.moc, "build_index_plan", return_value={"status": "proposed", "project_mocs": [], "area_mocs": []}):
            first = maintenance.build_maintenance_digest(self.vault, "2026-08-04", limit=10)
            second = maintenance.build_maintenance_digest(self.vault, "2026-08-04", limit=10)

        self.assertTrue(first["read_only"])
        self.assertEqual(first, second)
        self.assertEqual(first["items"][0]["kind"], "conflict")
        self.assertIn("evidence", first["items"][0])
        self.assertIn("recommended_action", first["items"][0])
        self.assertTrue(first["items"][0]["requires_confirmation"])
        self.assertLessEqual(len(first["items"]), 10)
        self.assertEqual(first["snapshot_digest"], "c" * 64)
        self.assertEqual(first["policy_status"]["policy_version"], 1)
        self.assertTrue(all("item_id" in item for item in first["items"]))

    def test_digest_caps_items_and_link_proposals(self):
        many_links = [
            {"target": f"20-Areas/{index}.md", "reasons": ["shared owner"], "kind": "knowledge"}
            for index in range(20)
        ]
        with mock.patch.object(maintenance.recall, "build_vault_snapshot", return_value=copy.deepcopy(self.snapshot)), \
             mock.patch.object(maintenance.freshness, "find_conflicts", return_value=[]), \
             mock.patch.object(maintenance.linker, "suggest_links", return_value=many_links), \
             mock.patch.object(maintenance.moc, "build_index_plan", return_value={"status": "noop", "project_mocs": [], "area_mocs": []}):
            digest = maintenance.build_maintenance_digest(self.vault, "2026-08-04", limit=3)

        self.assertEqual(len(digest["items"]), 3)
        self.assertLessEqual(digest["counts"].get("link", 0), 5)
        self.assertEqual(digest["unapplied_proposals"], 3)

    def test_digest_reuses_supplied_snapshot_result(self):
        supplied = SimpleNamespace(status="complete", snapshot_digest="d" * 64)
        with mock.patch.object(
            maintenance.recall,
            "build_vault_snapshot",
            side_effect=AssertionError("must reuse supplied snapshot"),
        ), mock.patch.object(maintenance.freshness, "find_conflicts", return_value=[]), mock.patch.object(
            maintenance.moc,
            "build_index_plan",
            return_value={"status": "noop", "project_mocs": [], "area_mocs": []},
        ):
            digest = maintenance.build_maintenance_digest(
                self.vault,
                "2026-08-04",
                limit=3,
                snapshot_result=supplied,
            )

        self.assertEqual(digest["snapshot_digest"], "d" * 64)


if __name__ == "__main__":
    unittest.main()
