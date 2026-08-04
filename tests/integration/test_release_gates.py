import hashlib
import json
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOC_PATHS = (
    ROOT / "README.md",
    ROOT / "skills" / "writing" / "SKILL.md",
    ROOT / "skills" / "lifecycle" / "SKILL.md",
    ROOT / "skills" / "link" / "SKILL.md",
    ROOT / "skills" / "recall" / "SKILL.md",
)
sys.path.insert(0, str(ROOT / "hooks" / "lib"))

import freshness
import linker
import moc
import policy
import recall


def _tree_digest(root):
    digest = hashlib.sha256()
    root = Path(root)
    if not root.exists():
        return digest.hexdigest()
    for path in sorted((item for item in root.rglob("*") if item.is_file()), key=lambda item: str(item).casefold()):
        relative = path.relative_to(root).as_posix()
        digest.update(relative.encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _controlled_benchmark():
    """Run the existing 30-case recall benchmark on its controlled fixture."""
    from tests.integration.test_recall_real_vault import CASES, RecallBenchmarkTest

    fixture = RecallBenchmarkTest("test_benchmark_thresholds_and_read_only_behavior")
    fixture.setUp()
    try:
        recall_cases = [
            case
            for case in CASES
            if case["category"]
            in {"project_recall", "decision_recall", "related_note_discovery"}
        ]
        recall_hits = 0
        link_hits = 0
        link_total = 0
        freshness_hits = 0
        freshness_total = 0
        for case in CASES:
            operation = case.get("operation")
            if operation == "freshness":
                report = freshness.scan_freshness(fixture.vault, "2026-08-04")
                item = next(item for item in report["items"] if item["path"] == case["path"])
                freshness_hits += item["status"] == case["expected_status"]
                freshness_total += 1
            elif operation == "link":
                suggestions = linker.suggest_links(fixture.vault, case["path"])
                targets = {item["target"] for item in suggestions if item.get("kind") != "moc"}
                link_hits += case["expected_target"] in targets
                link_total += 1
            elif operation == "moc":
                result = moc.build_moc_plan(fixture.vault, case["owner"])
                if result["status"] != case["expected_status"]:
                    raise AssertionError("moc benchmark mismatch:" + case["id"])
            elif operation == "query":
                observed = recall.parse_recall_query(case["prompt"], case["context"])
                if observed["quadrant"] != case["expected_quadrant"]:
                    raise AssertionError("query benchmark mismatch:" + case["id"])
            else:
                packet = recall.recall(
                    fixture.vault,
                    recall.parse_recall_query(case["prompt"], case["context"]),
                    limit=case["max_reads"],
                )
                canonical_paths = [item["path"] for item in packet["canonical"]]
                recall_hits += any(expected in canonical_paths for expected in case["canonical_paths"])
        return {
            "top3_accuracy": recall_hits / len(recall_cases),
            "link_precision": link_hits / link_total if link_total else 1.0,
            "freshness_accuracy": freshness_hits / freshness_total if freshness_total else 1.0,
        }
    finally:
        fixture.tearDown()


def run_release_gate(vault_root):
    """Compose read-only policy, benchmark, and onboarding audit evidence."""
    from tests.helpers import audit_vault

    before_digest = _tree_digest(vault_root)
    contract = policy.load_policy(vault_root)
    policy_status = policy.policy_status(vault_root, contract, require_source_sync=False)
    benchmark = _controlled_benchmark()
    try:
        audit = audit_vault(vault_root, contract)
        audit_summary = {
            "owner_coverage": audit["owner_coverage"],
            "hard_validation_failures": len(audit["hard_validation_failures"]),
            "stale_dated_notes": list(audit["stale_dated_notes"]),
            "orphan_notes": list(audit["orphan_notes"]),
            "unresolved_wikilinks": list(audit["unresolved_wikilinks"]),
            "policy_source_drift": list(audit["policy_source_drift"]),
        }
    except (OSError, TypeError, ValueError, KeyError) as exc:
        audit_summary = {"audit_error": str(exc)}
    after_digest = _tree_digest(vault_root)
    return {
        "policy_ok": bool(policy_status.get("ok")),
        "policy_version": policy_status.get("policy_version"),
        "policy_digest": policy_status.get("policy_digest"),
        "source_policy_errors": list(policy_status.get("errors") or []),
        **benchmark,
        "vault_writes": 0 if before_digest == after_digest else 1,
        "before_digest": before_digest,
        "after_digest": after_digest,
        "audit": audit_summary,
        "read_only": True,
    }


class ReleaseGateTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self._tmp.name) / "vault"
        (self.vault / "docs").mkdir(parents=True)
        (self.vault / "docs" / "FILE-ROUTING-GUIDE.md").write_text(
            "# drifted source\n", encoding="utf-8"
        )
        (self.vault / "docs" / "FILE-CONTENT-SPEC.md").write_text(
            "# drifted source\n", encoding="utf-8"
        )

    def tearDown(self):
        self._tmp.cleanup()

    def test_docs_state_the_four_hard_guarantees(self):
        docs = "\n".join(path.read_text(encoding="utf-8") for path in DOC_PATHS)
        for phrase in (
            "写入不污染",
            "召回不误导",
            "维护不失控",
            "可解释、可验证、可回滚",
        ):
            self.assertIn(phrase, docs)

    def test_release_gate_reports_thresholds_source_drift_and_zero_writes(self):
        from tests.integration.test_release_gates import run_release_gate

        result = run_release_gate(str(self.vault))
        self.assertFalse(result["policy_ok"])
        self.assertTrue(result["source_policy_errors"])
        self.assertEqual(result["vault_writes"], 0)
        self.assertGreaterEqual(result["top3_accuracy"], 0.90)
        self.assertGreaterEqual(result["link_precision"], 0.85)
        self.assertGreaterEqual(result["freshness_accuracy"], 0.95)
        self.assertEqual(result["before_digest"], result["after_digest"])


if __name__ == "__main__":
    unittest.main()
