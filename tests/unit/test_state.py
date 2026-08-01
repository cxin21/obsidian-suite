import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "hooks", "lib"))
import state

class StateTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        state.set_state_dir(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_drop_then_valid(self):
        state.drop_skill_marker()
        self.assertTrue(state.has_valid_skill_marker())

    def test_expired_marker(self):
        state.drop_skill_marker()
        state.SKILL_MARKER_TTL = -1
        self.assertFalse(state.has_valid_skill_marker())
        state.SKILL_MARKER_TTL = 300

    def test_log_write_bounded(self):
        for i in range(250):
            state.log_write(f"note-{i}.md")
        d = state.load_state()
        self.assertEqual(len(d["writes"]), 200)
        self.assertEqual(d["writes"][-1]["path"], "note-249.md")

    def test_save_load_roundtrip(self):
        self.assertTrue(state.drop_skill_marker())
        d = state.load_state()
        self.assertIn("skill_marker_at", d)

    def test_state_corruption_fail_open(self):
        import json
        with open(state._state_file(), "w", encoding="utf-8") as f:
            f.write("{broken json")
        self.assertTrue(state.has_valid_skill_marker())

if __name__ == "__main__":
    unittest.main()
