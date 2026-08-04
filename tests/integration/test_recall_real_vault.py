import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "hooks", "lib"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

import freshness
import linker
import moc
import recall
import tests.helpers as h


FIXTURE_PATH = os.path.join(
    os.path.dirname(__file__), "..", "fixtures", "recall_cases.json"
)
with open(FIXTURE_PATH, encoding="utf-8") as handle:
    CASES = json.load(handle)


class RecallBenchmarkTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = self._tmp.name
        self._write(
            "INDEX.md",
            "---\nokm: timeless\ntitle: Vault Index\ncreated: 2026-08-03\n"
            "tags: [index, vault, navigation]\nstatus: active\nkind: knowledge\n---\n"
            "[[90-MOCs/alpha]]\n[[10-Projects/alpha/decision]]\n",
        )
        self._write(
            "90-MOCs/alpha.md",
            "---\nokm: timeless\ntitle: Alpha MOC\ncreated: 2026-08-03\n"
            "tags: [moc, alpha, index]\nstatus: active\nkind: knowledge\n---\n"
            "[[10-Projects/alpha/decision]]\n[[10-Projects/alpha/architecture]]\n",
        )
        project_notes = (
            ("decision", "Alpha Decision", "decision", "decision architecture"),
            ("architecture", "Alpha Architecture", "knowledge", "architecture design"),
            ("research", "Alpha Research", "knowledge", "research evidence"),
            ("notes", "Alpha Notes", "knowledge", "notes context"),
            ("plan", "Alpha Plan", "plan", "plan milestones"),
        )
        for name, title, kind, body in project_notes:
            relative = (
                "40-Archive/plans/alpha-plan.md"
                if name == "plan"
                else f"10-Projects/alpha/{name}.md"
            )
            self._write_note(
                relative,
                title,
                kind,
                "alpha",
                "alpha",
                body,
            )
        self._write_note("20-Areas/related/related.md", "Area Related", "knowledge", "alpha", "", "related context")
        self._write_note("20-Areas/current.md", "Current", "decision", "alpha", "", "current", "2026-12-31")
        self._write_note("20-Areas/stale.md", "Stale", "decision", "alpha", "", "stale", "2026-08-01")
        self._write_note("20-Areas/invalid.md", "Invalid", "decision", "alpha", "", "invalid", "not-a-date")
        self._write_note("20-Areas/timeless.md", "Timeless", "knowledge", "alpha", "", "timeless")
        self._write_note(
            "20-Areas/conflict-a.md",
            "Conflict A",
            "knowledge",
            "alpha",
            "",
            "conflict",
            extra="conflicts_with: [[20-Areas/conflict-b]]\n",
        )
        self._write_note("20-Areas/conflict-b.md", "Conflict B", "knowledge", "alpha", "", "conflict")
        self._write_note("20-Areas/same-title-a.md", "Same Title", "decision", "alpha", "", "same", "2026-09-01")
        self._write_note("20-Areas/same-title-b.md", "Same Title", "decision", "alpha", "", "same", "2026-08-06")
        self._write_note("20-Areas/beta-source.md", "Beta Source", "knowledge", "beta", "beta", "database source")
        self._write_note("20-Areas/beta-target.md", "Beta Target", "knowledge", "beta", "beta", "database target")
        self._write_note("20-Areas/beta-related.md", "Beta Related", "knowledge", "beta", "beta", "database related")
        self._write_note("40-Archive/old.md", "Old Decision", "decision", "alpha", "alpha", "old", "2025-01-01", status="archived")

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
        kind,
        owner,
        project,
        body,
        valid_until=None,
        status="active",
        extra="",
    ):
        okm = "dated" if valid_until else "timeless"
        deadline = f"valid_until: {valid_until}\n" if valid_until else ""
        project_line = f"project: {project}\n" if project else ""
        content = (
            "---\n"
            f"okm: {okm}\n"
            f"title: {title}\n"
            "created: 2026-08-03\n"
            "tags: [alpha, benchmark, knowledge]\n"
            f"status: {status}\n"
            f"kind: {kind}\n"
            f"owner: {owner}\n"
            f"{project_line}"
            f"{deadline}"
            f"{extra}"
            "---\n"
            f"# {title}\n{body}\n"
        )
        self._write(relative, content)

    def test_fixture_has_thirty_cases_and_all_categories(self):
        self.assertEqual(len(CASES), 30)
        self.assertEqual(
            {case["category"] for case in CASES},
            {
                "project_recall",
                "decision_recall",
                "related_note_discovery",
                "freshness_review",
                "conflict_discovery",
                "link_suggestion",
                "moc_planning",
                "missing_context",
            },
        )
        for case in CASES:
            self.assertLessEqual(case["max_reads"], recall.READ_BUDGET)
            self.assertIn("forbidden_paths", case)

    def test_benchmark_thresholds_and_read_only_behavior(self):
        recall_cases = [
            case
            for case in CASES
            if case["category"] in {"project_recall", "decision_recall", "related_note_discovery"}
        ]
        recall_hits = 0
        link_hits = 0
        link_total = 0
        freshness_hits = 0
        freshness_total = 0
        for case in CASES:
            operation = case.get("operation")
            if operation == "freshness":
                report = freshness.scan_freshness(self.vault, "2026-08-04")
                item = next(item for item in report["items"] if item["path"] == case["path"])
                freshness_hits += item["status"] == case["expected_status"]
                freshness_total += 1
                continue
            if operation == "conflict":
                pairs = {
                    tuple(item["paths"])
                    for item in freshness.find_conflicts(self.vault)
                }
                expected = tuple(sorted((case["path"], case["expected_target"]), key=str.casefold))
                self.assertIn(expected, pairs)
                continue
            if operation == "link":
                result = linker.suggest_links(self.vault, case["path"])
                targets = {item["target"] for item in result if item.get("kind") != "moc"}
                link_hits += case["expected_target"] in targets
                link_total += 1
                continue
            if operation == "moc":
                result = moc.build_moc_plan(self.vault, case["owner"])
                self.assertEqual(result["status"], case["expected_status"])
                continue
            if operation == "query":
                query = recall.parse_recall_query(case["prompt"], case["context"])
                self.assertEqual(query["quadrant"], case["expected_quadrant"])
                self.assertEqual(query["missing_context"], case.get("expected_missing", []))
                continue
            audit = h.recall_read_only(
                self.vault,
                recall.parse_recall_query(case["prompt"], case["context"]),
                limit=case["max_reads"],
            )
            self.assertTrue(audit["unchanged"])
            self.assertTrue(audit["deterministic"])
            packet = audit["packet"]
            paths = [item["path"] for item in packet["canonical"] + packet["related"]]
            self.assertLessEqual(len(paths), case["max_reads"])
            self.assertTrue(all(forbidden not in paths for forbidden in case["forbidden_paths"]))
            recall_hits += any(
                expected in [item["path"] for item in packet["canonical"]]
                for expected in case["canonical_paths"]
            )
        top3_accuracy = recall_hits / len(recall_cases)
        link_precision = link_hits / link_total
        freshness_accuracy = freshness_hits / freshness_total
        self.assertGreaterEqual(top3_accuracy, 0.9)
        self.assertGreaterEqual(link_precision, 0.85)
        self.assertGreaterEqual(freshness_accuracy, 0.95)
        print(
            "RECALL_BENCHMARK="
            + json.dumps(
                {
                    "cases": len(CASES),
                    "top3_accuracy": top3_accuracy,
                    "link_precision": link_precision,
                    "freshness_accuracy": freshness_accuracy,
                    "vault_writes": 0,
                },
                sort_keys=True,
            )
        )


@unittest.skipUnless(
    os.environ.get("OBSIDIAN_VAULT_PATH")
    and os.path.isdir(os.environ.get("OBSIDIAN_VAULT_PATH", "")),
    "OBSIDIAN_VAULT_PATH is not configured",
)
class ConfiguredRealVaultRecallTest(unittest.TestCase):
    def test_configured_vault_recall_is_bounded_deterministic_and_read_only(self):
        root = os.environ["OBSIDIAN_VAULT_PATH"]
        query = recall.parse_recall_query(
            "Recall the previous decision", {"owner": "alpha"}
        )
        audit = h.recall_read_only(root, query, limit=recall.READ_BUDGET)
        self.assertTrue(audit["unchanged"])
        self.assertTrue(audit["deterministic"])
        packet = audit["packet"]
        self.assertLessEqual(
            len(packet["canonical"]) + len(packet["related"]), recall.READ_BUDGET
        )
        self.assertEqual(packet["read_budget"], recall.READ_BUDGET)
        self.assertTrue(all(".obsidian" not in item["path"] for item in packet["canonical"] + packet["related"]))
        print(
            "REAL_VAULT_RECALL="
            + json.dumps(
                {
                    "root": root,
                    "snapshot_digest": packet["snapshot_digest"],
                    "canonical_count": len(packet["canonical"]),
                    "related_count": len(packet["related"]),
                    "read_budget": packet["read_budget"],
                    "vault_writes": 0,
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
