import hashlib
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "hooks", "lib"))

import linker
import recall


class LinkerTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = self._tmp.name
        self._write(
            "10-Projects/alpha/source.md",
            "---\nokm: timeless\ntitle: Alpha Source\ncreated: 2026-08-03\n"
            "tags: [alpha, database]\nstatus: active\nkind: knowledge\n"
            "owner: alpha\nproject: alpha\n---\n# Source\n"
            "Database architecture. [[10-Projects/alpha/source]] [[Missing Target]]\n",
        )
        self._write(
            "20-Areas/reciprocal.md",
            "---\nokm: timeless\ntitle: Reciprocal Database Note\ncreated: 2026-08-03\n"
            "tags: [alpha, database]\nstatus: active\nkind: knowledge\n"
            "owner: alpha\nproject: alpha\n---\n# Reciprocal\n"
            "[[10-Projects/alpha/source]]\n",
        )
        self._write(
            "20-Areas/one-way.md",
            "---\nokm: timeless\ntitle: One Way Database Note\ncreated: 2026-08-03\n"
            "tags: [alpha, database]\nstatus: active\nkind: decision\n"
            "owner: alpha\nproject: alpha\n---\n# One Way\n",
        )
        self._write(
            "30-Resources/alpha-moc.md",
            "---\nokm: timeless\ntitle: Alpha MOC\ncreated: 2026-08-03\n"
            "tags: [alpha, navigation]\nstatus: active\nkind: moc\n---\n# MOC\n"
            "[[10-Projects/alpha/source]]\n[[20-Areas/reciprocal]]\n"
            "[[20-Areas/one-way]]\n",
        )
        self._write(
            "40-Archive/old-database.md",
            "---\nokm: timeless\ntitle: Old Database Note\ncreated: 2025-01-01\n"
            "tags: [alpha, database]\nstatus: archived\nkind: knowledge\n"
            "owner: alpha\nproject: alpha\n---\n# Old\n",
        )

    def tearDown(self):
        self._tmp.cleanup()

    def _write(self, relative, content):
        path = os.path.join(self.vault, *relative.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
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

    def test_suggestions_explain_reciprocity_and_exclude_invalid_targets(self):
        before = self._digest()
        suggestions = linker.suggest_links(self.vault, "10-Projects/alpha/source.md")
        after = self._digest()
        by_target = {item["target"]: item for item in suggestions}

        self.assertEqual(before, after)
        self.assertIn("20-Areas/reciprocal.md", by_target)
        self.assertIn("20-Areas/one-way.md", by_target)
        self.assertTrue(by_target["20-Areas/reciprocal.md"]["reciprocal"])
        self.assertFalse(by_target["20-Areas/one-way.md"]["reciprocal"])
        self.assertIn("shared owner", by_target["20-Areas/one-way.md"]["reasons"])
        self.assertIn("existing MOC membership", by_target["20-Areas/one-way.md"]["reasons"])
        self.assertNotIn("10-Projects/alpha/source.md", by_target)
        self.assertNotIn("Missing Target", by_target)
        self.assertEqual(len(by_target), len(suggestions))
        for item in suggestions:
            self.assertIn("target", item)
            self.assertIn("score", item)
            self.assertIn("reasons", item)
            self.assertIn("reciprocal", item)
            self.assertIn("kind", item)
            self.assertIn("apply_operation", item)

    def test_archived_target_requires_historical_context(self):
        current = linker.suggest_links(self.vault, "10-Projects/alpha/source.md")
        self.assertNotIn("40-Archive/old-database.md", {item["target"] for item in current})
        self._write(
            "10-Projects/alpha/source.md",
            "---\nokm: timeless\ntitle: Alpha Source\ncreated: 2026-08-03\n"
            "tags: [alpha, database]\nstatus: active\nkind: knowledge\n"
            "owner: alpha\nproject: alpha\n---\n# Source\n"
            "Historical context for the database decision.\n",
        )
        historical = linker.suggest_links(self.vault, "10-Projects/alpha/source.md")
        archived = next(
            item for item in historical if item["target"] == "40-Archive/old-database.md"
        )
        self.assertIn("historical context", archived["reasons"])

    def test_moc_threshold_returns_advisory_plan_without_operations(self):
        for index in range(5):
            self._write(
                f"20-Areas/strong-{index}.md",
                "---\nokm: timeless\ntitle: Strong Database Note %d\ncreated: 2026-08-03\n"
                "tags: [alpha, database]\nstatus: active\nkind: knowledge\n"
                "owner: alpha\nproject: alpha\n---\n# Strong\n"
                "[[10-Projects/alpha/source]]\n" % index,
            )
        result = linker.suggest_links(self.vault, "10-Projects/alpha/source.md")
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["kind"], "moc")
        self.assertIsNone(result[0]["apply_operation"])
        targets = result[0]["moc_plan"]["targets"]
        self.assertGreaterEqual(len(targets), 5)
        self.assertTrue(
            set(f"20-Areas/strong-{index}.md" for index in range(5)).issubset(targets)
        )
        self.assertEqual(targets, sorted(targets, key=str.casefold))

    def test_idempotent_rerun_and_path_traversal_rejection(self):
        first = linker.suggest_links(self.vault, "10-Projects/alpha/source.md")
        second = linker.suggest_links(self.vault, "10-Projects/alpha/source.md")
        self.assertEqual(first, second)
        with self.assertRaisesRegex(ValueError, "path_traversal"):
            linker.suggest_links(self.vault, "../outside.md")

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
            linker.recall,
            "build_vault_snapshot",
            side_effect=AssertionError("must reuse supplied snapshot"),
        ):
            reused = linker.suggest_links(
                self.vault,
                "10-Projects/alpha/source.md",
                snapshot_result=result,
                policy_status=snapshot["policy_status"],
            )

        self.assertEqual(
            {item["target"] for item in reused},
            {
                item["target"]
                for item in linker.suggest_links(
                    self.vault, "10-Projects/alpha/source.md"
                )
            },
        )


if __name__ == "__main__":
    unittest.main()
