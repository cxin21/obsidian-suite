import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "hooks", "lib"))

import recall_ranker


FIXTURE = os.path.join(os.path.dirname(__file__), "..", "fixtures", "recall_rank_cases.json")


def note(path, title, owner="unknown", kind="knowledge", status="active", body="", source_layer="note", project=None, valid_until=None, wikilinks=None):
    return {
        "path": path,
        "title": title,
        "owner": owner,
        "kind": kind,
        "status": status,
        "body": body,
        "source_layer": source_layer,
        "project": project,
        "valid_until": valid_until,
        "wikilinks": wikilinks or [],
        "tags": [],
        "confidence": 0.9,
        "frontmatter": {},
    }


class RecallRankerTest(unittest.TestCase):
    def setUp(self):
        self.notes = [
            note("10-Projects/alpha/decision.md", "Alpha Decision", owner="alpha", kind="decision", project="alpha", body="decision index"),
            note("20-Areas/research.md", "Research Notes", owner="alpha", body="related evidence", project="alpha"),
            note("30-Resources/reference.md", "Reference Card", body="reference"),
            note("INDEX.md", "Vault Index", source_layer="index", body="[[10-Projects/alpha/decision]]"),
            note("40-Archive/old.md", "Old Decision", kind="decision", status="archived", body="old decision"),
        ]

    def test_score_returns_deterministic_float(self):
        query = {"owner": "alpha", "requested_kind": "decision", "keywords": ["decision"]}
        first = recall_ranker.score_note(self.notes[0], query)
        second = recall_ranker.score_note(self.notes[0], query)
        self.assertIsInstance(first, float)
        self.assertEqual(first, second)

    def test_owner_project_kind_and_lexical_precedence(self):
        ranked = recall_ranker.rank_candidates(
            self.notes,
            {"owner": "alpha", "project": "alpha", "requested_kind": "decision", "keywords": ["decision"]},
            limit=3,
        )
        self.assertEqual(ranked[0]["path"], "10-Projects/alpha/decision.md")
        self.assertIn("score_breakdown", ranked[0])
        self.assertTrue(ranked[0]["reasons"])

    def test_archived_notes_are_historical_only(self):
        ranked = recall_ranker.rank_candidates(self.notes, {"requested_kind": "decision", "keywords": ["decision"]}, limit=8)
        archived = next(item for item in ranked if item["path"] == "40-Archive/old.md")
        self.assertTrue(archived["historical"])
        self.assertTrue(all(not item["historical"] for item in ranked[:3]))

    def test_explicit_moc_link_and_missing_owner_are_explainable(self):
        ranked = recall_ranker.rank_candidates(
            self.notes,
            {"keywords": ["decision"], "linked_paths": ["10-Projects/alpha/decision.md"]},
            limit=3,
        )
        self.assertIn("explicit link", ranked[0]["reasons"])
        self.assertIn("missing owner", recall_ranker.score_breakdown(self.notes[0], {"keywords": ["decision"]}))

    def test_stable_path_tiebreak(self):
        candidates = [note("20-Areas/z.md", "Same"), note("20-Areas/a.md", "Same")]
        ranked = recall_ranker.rank_candidates(candidates, {}, limit=2)
        self.assertEqual([item["path"] for item in ranked], ["20-Areas/a.md", "20-Areas/z.md"])

    def test_thirty_case_fixture_hits_top_three(self):
        with open(FIXTURE, encoding="utf-8") as handle:
            fixture = json.load(handle)
        self.assertEqual(len(fixture["cases"]), 30)
        hits = 0
        for case in fixture["cases"]:
            ranked = recall_ranker.rank_candidates(self.notes, case["query"], limit=3)
            observed = [item["path"] for item in ranked if not item["historical"]][:3]
            hits += observed == case["expected_top3"]
        self.assertGreaterEqual(hits / len(fixture["cases"]), 0.9)


if __name__ == "__main__":
    unittest.main()
