import os
import unittest


ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DOC_PATHS = (
    "README.md",
    "skills/writing/SKILL.md",
    "skills/lifecycle/SKILL.md",
    "skills/link/SKILL.md",
    "skills/recall/SKILL.md",
)


class RecallDocsSyncTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        values = []
        for path in DOC_PATHS:
            with open(os.path.join(ROOT, path), encoding="utf-8") as handle:
                values.append(handle.read())
        cls.docs = "\n".join(values)

    def test_required_paths_and_operating_loop_terms_are_documented(self):
        for path in DOC_PATHS:
            self.assertTrue(os.path.isfile(os.path.join(ROOT, path)), path)
        for term in ("INDEX", "MOC", "canonical", "related", "freshness", "conflicts", "gaps"):
            self.assertIn(term, self.docs)
        self.assertRegex(self.docs.lower(), r"read budget.{0,80}8")
        self.assertRegex(self.docs.lower(), r"link suggestions?.{0,100}(5|five)")
        self.assertIn("ranking reasons", self.docs.lower())
        self.assertIn("source layers", self.docs.lower())
        self.assertIn("advisory", self.docs.lower())
        self.assertIn("accepted", self.docs.lower())
        self.assertIn("capability", self.docs.lower())
        for forbidden in ("automatic merge", "automatic archive", "automatic deletion", "automatic reorder"):
            self.assertIn(forbidden, self.docs.lower())
        self.assertIn("four-quadrant", self.docs.lower())
        self.assertIn("90%", self.docs)
        self.assertIn("85%", self.docs)
        self.assertIn("95%", self.docs)

    def test_examples_cover_recall_and_rejected_operation(self):
        self.assertIn("End-to-end recall example", self.docs)
        self.assertIn("Rejected-operation example", self.docs)
        self.assertIn("apply_operation", self.docs)
        self.assertIn("verify_manifest", self.docs)


if __name__ == "__main__":
    unittest.main()
