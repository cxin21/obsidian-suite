import hashlib
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "hooks", "lib"))

import moc
import recall
import transaction


class MocTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = self._tmp.name
        for index in range(4):
            self._write_note(
                f"20-Areas/alpha-{index}.md",
                f"Alpha Note {index}",
                owner="alpha",
                project="alpha",
            )
        self._write_note(
            "40-Archive/old-alpha.md",
            "Old Alpha",
            owner="alpha",
            project="alpha",
            status="archived",
        )
        self._write("20-Areas/broken.md", "---\nnot: [valid\n# Broken\n")

    def tearDown(self):
        self._tmp.cleanup()

    def _write(self, relative, content):
        path = os.path.join(self.vault, *relative.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(content)

    def _write_note(
        self,
        relative,
        title,
        owner="alpha",
        project="alpha",
        status="active",
    ):
        self._write(
            relative,
            "---\nokm: timeless\ntitle: %s\ncreated: 2026-08-03\n"
            "tags: [alpha, moc, knowledge]\nstatus: %s\nkind: knowledge\n"
            "owner: %s\nproject: %s\n---\n# %s\n"
            % (title, status, owner, project, title),
        )

    def _digest(self):
        digest = hashlib.sha256()
        for root, _, files in os.walk(self.vault):
            for name in sorted(files):
                path = os.path.join(root, name)
                digest.update(os.path.relpath(path, self.vault).encode("utf-8"))
                with open(path, "rb") as handle:
                    digest.update(handle.read())
        return digest.hexdigest()

    def test_four_canonical_notes_produce_noop(self):
        plan = moc.build_moc_plan(self.vault, "alpha")
        self.assertEqual(plan["status"], "noop")
        self.assertEqual(plan["canonical_count"], 4)
        self.assertEqual(plan["operations"], [])
        self.assertTrue(plan["read_only"])

    def test_five_notes_produce_moc_and_reciprocal_backlink_operations(self):
        self._write_note("20-Areas/alpha-4.md", "Alpha Note 4")
        before = self._digest()
        plan = moc.build_moc_plan(self.vault, "alpha")
        self.assertEqual(before, self._digest())
        self.assertEqual(plan["status"], "proposed")
        self.assertEqual(plan["canonical_count"], 5)
        self.assertEqual(len(plan["notes"]), 5)
        self.assertNotIn("old-alpha", plan["body"])
        self.assertNotIn("broken", plan["body"])
        self.assertTrue(all("[[20-Areas/alpha-" in plan["body"] for _ in [0]))
        self.assertEqual(len(plan["operations"]), 6)
        self.assertTrue(
            any(
                operation["type"] == "create" and operation["target"] == plan["moc_path"]
                for operation in plan["operations"]
            )
        )
        backlink_ops = [
            operation
            for operation in plan["operations"]
            if operation["target"] != plan["moc_path"]
        ]
        self.assertEqual(len(backlink_ops), 5)
        self.assertTrue(all(plan["moc_path"].replace(".md", "") in operation["content"] for operation in backlink_ops))

    def test_index_plan_lists_mocs_and_is_manifest_serializable(self):
        self._write(
            "90-MOCs/project.md",
            "---\nokm: timeless\ntitle: Project MOC\ncreated: 2026-08-03\n"
            "tags: [project, moc, index]\nstatus: active\nkind: knowledge\n---\n"
            "[[10-Projects/example]]\n",
        )
        self._write(
            "90-MOCs/area.md",
            "---\nokm: timeless\ntitle: Area MOC\ncreated: 2026-08-03\n"
            "tags: [area, moc, index]\nstatus: active\nkind: knowledge\n---\n"
            "[[20-Areas/alpha-0]]\n",
        )
        before = self._digest()
        first = moc.build_index_plan(self.vault)
        second = moc.build_index_plan(self.vault)
        self.assertEqual(first, second)
        self.assertEqual(before, self._digest())
        self.assertIn("90-MOCs/project.md", first["project_mocs"])
        self.assertIn("90-MOCs/area.md", first["area_mocs"])
        self.assertIn("policy", first)
        self.assertIn("stale_count", first)
        self.assertIn("orphan_count", first)
        self.assertIn("unresolved_conflicts", first)
        manifest = transaction.build_manifest(
            self.vault,
            first["operations"],
            policy_version=1,
            quadrant="共同已知",
            confidence=0.9,
        )
        self.assertTrue(manifest["manifest_id"])

    def test_index_plan_reuses_supplied_snapshot_result(self):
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
            moc.recall,
            "build_vault_snapshot",
            side_effect=AssertionError("must reuse supplied snapshot"),
        ):
            plan = moc.build_index_plan(
                self.vault,
                snapshot_result=result,
                policy_status=snapshot["policy_status"],
            )

        self.assertEqual(plan["snapshot_digest"], snapshot["snapshot_digest"])


if __name__ == "__main__":
    unittest.main()
