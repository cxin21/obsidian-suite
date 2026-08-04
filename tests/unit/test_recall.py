import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "hooks", "lib"))

import recall


class RecallTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = self._tmp.name
        self._write(
            "INDEX.md",
            "---\nokm: timeless\ntitle: Vault Index\ncreated: 2026-08-03\n"
            "tags: [index, vault, navigation]\nstatus: active\nkind: moc\n---\n"
            "# Index\n[[10-Projects/alpha/decision]]\n",
        )
        self._write(
            "10-Projects/alpha/decision.md",
            "---\nokm: dated\ntitle: Alpha Decision\ncreated: 2026-08-03\n"
            "tags: [alpha, decision, project]\nstatus: active\nkind: decision\n"
            "valid_until: 2026-12-31\nowner: alpha\n---\n# Decision\n"
            "Choose the local index approach.\n[[20-Areas/research]]\n",
        )
        self._write(
            "20-Areas/research.md",
            "---\nokm: timeless\ntitle: Research Notes\ncreated: 2026-08-03\n"
            "tags: [research, notes, area]\nstatus: active\nkind: knowledge\n"
            "owner: alpha\n---\n# Research\nRelated evidence.\n",
        )
        self._write(
            "30-Resources/reference.md",
            "---\nokm: timeless\ntitle: Reference Card\ncreated: 2026-08-03\n"
            "tags: [reference, resource, card]\nstatus: active\nkind: knowledge\n"
            "---\n# Reference\nUseful context.\n",
        )
        self._write(
            "40-Archive/old.md",
            "---\nokm: timeless\ntitle: Old Decision\ncreated: 2025-01-01\n"
            "tags: [old, decision, archive]\nstatus: archived\nkind: decision\n"
            "---\n# Old\nHistorical context.\n",
        )
        self._write(".obsidian/runtime.md", "not a note\n")

    def tearDown(self):
        self._tmp.cleanup()

    def _write(self, relative, content):
        path = os.path.join(self.vault, *relative.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(content)

    def test_common_known_context_does_not_create_missing_question(self):
        result = recall.parse_recall_query(
            "回忆之前的决定",
            {
                "target": "alpha",
                "background": "已有项目决策背景",
                "deliverable": "返回依据",
                "boundary": "只读",
            },
        )
        self.assertEqual(result["quadrant"], "共同已知")
        self.assertEqual(result["missing_context"], [])

    def test_missing_owner_is_reported_for_recall_prompt(self):
        result = recall.parse_recall_query("找一下之前的决定", {})
        self.assertEqual(result["intent"], "recall")
        self.assertIn("owner", result["missing_context"])

    def test_chinese_and_english_recall_triggers_are_recognized(self):
        chinese = recall.parse_recall_query("找相关笔记和上次的决定", {"owner": "alpha"})
        english = recall.parse_recall_query(
            "find the related decision from last time", {"owner": "alpha"}
        )
        self.assertEqual(chinese["intent"], "recall")
        self.assertEqual(english["intent"], "recall")
        self.assertTrue(chinese["keywords"])
        self.assertTrue(english["keywords"])

    def test_explicit_project_and_requested_kind_are_preserved(self):
        result = recall.parse_recall_query(
            "Recall the decision for alpha",
            {"project": "alpha", "requested_kind": "decision", "owner": "alpha"},
        )
        self.assertEqual(result["project"], "alpha")
        self.assertEqual(result["requested_kind"], "decision")

    def test_snapshot_digest_is_deterministic_and_skips_runtime(self):
        first = recall.build_vault_snapshot(self.vault)
        second = recall.build_vault_snapshot(self.vault)
        self.assertEqual(first["snapshot_digest"], second["snapshot_digest"])
        self.assertNotIn(".obsidian/runtime.md", first["notes"])
        self.assertEqual(first["notes"], second["notes"])

    def test_snapshot_result_can_be_reused_without_rescanning(self):
        original = recall.build_vault_snapshot(self.vault)
        result = SimpleNamespace(
            status="complete",
            notes=original["notes"],
            indexes=tuple(original["indexes"]),
            mocs=tuple(original["mocs"]),
            malformed=tuple(original["malformed"]),
            snapshot_digest=original["snapshot_digest"],
            files_scanned=len(original["notes"]),
            bytes_read=123,
            elapsed_ms=4,
        )
        with mock.patch.object(
            recall, "_note_meta", side_effect=AssertionError("must not rescan")
        ):
            reused = recall.build_vault_snapshot(self.vault, snapshot_result=result)

        self.assertEqual(reused["snapshot_digest"], original["snapshot_digest"])
        self.assertEqual(reused["notes"], original["notes"])
        self.assertEqual(reused["snapshot_status"], "complete")

    def test_incomplete_snapshot_is_reported_as_an_evidence_gap(self):
        original = recall.build_vault_snapshot(self.vault)
        result = SimpleNamespace(
            status="partial",
            notes=original["notes"],
            indexes=tuple(original["indexes"]),
            mocs=tuple(original["mocs"]),
            malformed=tuple(original["malformed"]),
            snapshot_digest=original["snapshot_digest"],
            files_scanned=len(original["notes"]),
            bytes_read=123,
            elapsed_ms=4,
        )
        packet = recall.recall(
            self.vault,
            {"keywords": ["decision"], "owner": "alpha"},
            snapshot_result=result,
        )

        self.assertIn("snapshot_partial", packet["gaps"])

    def test_empty_vault_returns_empty_packet(self):
        empty = tempfile.mkdtemp()
        try:
            packet = recall.recall(
                empty, recall.parse_recall_query("related notes", {"owner": "alpha"})
            )
        finally:
            os.rmdir(empty)
        self.assertEqual(packet["canonical"], [])
        self.assertEqual(packet["related"], [])
        self.assertIn("snapshot_digest", packet)
        self.assertEqual(packet["read_budget"], 8)

    def test_malformed_note_is_reported_without_breaking_recall(self):
        self._write("20-Areas/broken.md", "---\nnot: [valid\n# Broken\n")
        snapshot = recall.build_vault_snapshot(self.vault)
        self.assertIn("20-Areas/broken.md", snapshot["malformed"])

    def test_recall_packet_has_bounded_shape_and_limit(self):
        query = recall.parse_recall_query("related decision", {"owner": "alpha"})
        packet = recall.recall(self.vault, query, limit=2)
        self.assertEqual(
            set(packet),
            {
                "canonical",
                "related",
                "historical",
                "freshness",
                "conflicts",
                "gaps",
                "query",
                "snapshot_digest",
                "policy_status",
                "discovery",
                "read_budget",
            },
        )
        self.assertLessEqual(len(packet["canonical"]) + len(packet["related"]), 2)
        self.assertEqual(packet["read_budget"], 2)
        for item in packet["canonical"] + packet["related"]:
            self.assertTrue(
                {
                    "path",
                    "title",
                    "kind",
                    "owner",
                    "score",
                    "reason",
                    "freshness_status",
                    "source_layer",
                    "content_sha256",
                    "validation_status",
                    "route_status",
                    "authority_status",
                    "policy_version",
                    "policy_digest",
                    "reason_codes",
                }.issubset(item)
            )

    def test_policy_provenance_and_discovery_are_explainable(self):
        packet = recall.recall(
            self.vault,
            {
                "intent": "recall",
                "keywords": ["decision"],
                "owner": "alpha",
                "missing_context": [],
                "quadrant": "共同已知",
            },
        )
        self.assertLessEqual(packet["read_budget"], recall.READ_BUDGET)
        self.assertIn("INDEX.md", packet["discovery"]["index_paths"])
        self.assertTrue(packet["policy_status"]["read_only"])
        item = packet["canonical"][0]
        self.assertEqual(item["policy_version"], packet["policy_status"]["policy_version"])
        self.assertEqual(item["policy_digest"], packet["policy_status"]["policy_digest"])
        self.assertTrue(item["reason_codes"])

    def test_stale_active_notes_are_historical_not_current_canonical(self):
        self._write(
            "20-Areas/stale-decision.md",
            "---\nokm: dated\ntitle: Stale Decision\ncreated: 2020-01-01\n"
            "tags: [stale, decision, history]\nstatus: active\nkind: decision\n"
            "valid_until: 2020-01-02\nowner: alpha\n---\n# Stale\n",
        )
        packet = recall.recall(
            self.vault,
            {"keywords": ["decision"], "owner": "alpha", "as_of": "2026-08-04"},
        )
        current_paths = [item["path"] for item in packet["canonical"] + packet["related"]]
        historical_paths = [item["path"] for item in packet["historical"]]
        self.assertNotIn("20-Areas/stale-decision.md", current_paths)
        self.assertIn("20-Areas/stale-decision.md", historical_paths)
        self.assertEqual(
            next(item for item in packet["historical"] if item["path"] == "20-Areas/stale-decision.md")["freshness_status"],
            "stale",
        )

    def test_conflicts_are_evidence_backed_and_deterministic(self):
        self._write(
            "20-Areas/conflict-a.md",
            "---\nokm: timeless\ntitle: Conflict A\ncreated: 2026-01-01\n"
            "tags: [conflict, alpha, evidence]\nstatus: active\nkind: knowledge\n"
            "owner: alpha\nconflicts_with: [[20-Areas/conflict-b]]\n---\n# A\n",
        )
        self._write(
            "20-Areas/conflict-b.md",
            "---\nokm: timeless\ntitle: Conflict B\ncreated: 2026-01-01\n"
            "tags: [conflict, alpha, evidence]\nstatus: active\nkind: knowledge\n"
            "owner: alpha\n---\n# B\n",
        )
        packet = recall.recall(self.vault, {"keywords": ["conflict"], "owner": "alpha"})
        conflict = next(item for item in packet["conflicts"] if "20-Areas/conflict-a.md" in item["paths"])
        self.assertEqual(conflict["paths"], ["20-Areas/conflict-a.md", "20-Areas/conflict-b.md"])
        self.assertTrue(conflict["reasons"])
        self.assertTrue(conflict["evidence"])
        self.assertIn("dates", conflict)

    def test_empty_canonical_evidence_exposes_gap(self):
        empty = tempfile.mkdtemp()
        try:
            packet = recall.recall(empty, {"intent": "recall", "keywords": ["decision"]})
        finally:
            os.rmdir(empty)
        self.assertEqual(packet["canonical"], [])
        self.assertIn("canonical", packet["gaps"])
        self.assertNotIn("conclusion", packet)


if __name__ == "__main__":
    unittest.main()
