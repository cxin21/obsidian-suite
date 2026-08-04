import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "hooks", "lib"))
import guard

def w(fm, body="body"):
    return "---\n" + fm + "\n---\n" + body

class GuardTest(unittest.TestCase):
    def test_okm_missing(self):
        ok, _ = guard.check_freshness("no frontmatter", "10-Projects/x/a.md")
        self.assertFalse(ok)

    def test_kind_missing_knowledge_layer(self):
        ok, _ = guard.check_freshness(w("okm: dated\nvalid_until: 2026-12-01"), "20-Areas/x/a.md")
        self.assertFalse(ok)

    def test_kind_placeholder_value(self):
        ok, _ = guard.check_freshness(w("okm: dated\nkind: knowledge|decision|pointer|plan\nvalid_until: 2026-12-01"), "20-Areas/x/a.md")
        self.assertFalse(ok)

    def test_dated_without_valid_until(self):
        ok, _ = guard.check_freshness(w("okm: dated\nkind: decision"), "20-Areas/x/a.md")
        self.assertFalse(ok)

    def test_operational_kind_change(self):
        ok, _ = guard.check_freshness(w("okm: dated\nkind: change\nvalid_until: 2026-12-01"), "10-Projects/x/a.md")
        self.assertFalse(ok)

    def test_operational_kind_evidence(self):
        ok, _ = guard.check_freshness(w("okm: dated\nkind: evidence\nvalid_until: 2026-12-01"), "10-Projects/x/a.md")
        self.assertFalse(ok)

    def test_plan_outside_allowed(self):
        ok, _ = guard.check_freshness(w("okm: dated\nkind: plan\nvalid_until: 2026-12-01"), "10-Projects/x/plan.md")
        self.assertFalse(ok)

    def test_plan_in_archive_ok(self):
        ok, reason = guard.check_freshness(w("okm: dated\nkind: plan\nvalid_until: 2026-12-01"), "40-Archive/plans/p.md")
        self.assertTrue(ok, reason)

    def test_inbox_kind_not_required(self):
        ok, reason = guard.check_freshness(w("okm: dated"), "00-Inbox/processed/x.md")
        self.assertTrue(ok, reason)

    def test_valid_knowledge_note(self):
        ok, reason = guard.check_freshness(w("okm: dated\nkind: knowledge\nvalid_until: 2026-12-01"), "30-Resources/x.md")
        self.assertTrue(ok, reason)

    def test_timeless_no_valid_until_ok(self):
        ok, reason = guard.check_freshness(w("okm: timeless\nkind: knowledge"), "20-Areas/x/a.md")
        self.assertTrue(ok, reason)

    def test_root_file_only_okm(self):
        ok, reason = guard.check_freshness(w("okm: pointer"), "log.md")
        self.assertTrue(ok, reason)

    def test_crlf_frontmatter_remains_compatible(self):
        ok, reason = guard.check_freshness(
            "---\r\nokm: timeless\r\nkind: knowledge\r\n---\r\n# 内容",
            "20-Areas/语言/a.md",
        )
        self.assertTrue(ok, reason)

if __name__ == "__main__":
    unittest.main()
