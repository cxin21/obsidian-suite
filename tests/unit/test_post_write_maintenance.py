import importlib.util
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
MODULE_PATH = os.path.join(ROOT, "hooks", "post-write-processor.py")
SPEC = importlib.util.spec_from_file_location("post_write_processor", MODULE_PATH)
post_write_processor = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(post_write_processor)


class PostWriteMaintenanceTest(unittest.TestCase):
    def test_maintenance_reuses_bounded_snapshot_result(self):
        with tempfile.TemporaryDirectory() as vault:
            snapshot = SimpleNamespace(
                status="partial",
                snapshot_digest="e" * 64,
                policy_status={"ok": False, "errors": [], "warnings": [], "read_only": True},
            )
            digest = {
                "items": [],
                "counts": {"total": 0},
                "policy_status": snapshot.policy_status,
                "snapshot_digest": snapshot.snapshot_digest,
                "unapplied_proposals": 0,
                "read_only": True,
            }
            with mock.patch.object(post_write_processor.linker, "suggest_links", return_value=[]), mock.patch.object(
                post_write_processor.freshness,
                "scan_freshness",
                return_value={"items": []},
            ), mock.patch.object(
                post_write_processor.freshness,
                "find_conflicts",
                return_value=[],
            ), mock.patch.object(
                post_write_processor.recall,
                "build_vault_snapshot",
                side_effect=AssertionError("must reuse snapshot"),
            ), mock.patch.object(
                post_write_processor.maintenance,
                "build_maintenance_digest",
                return_value=digest,
            ) as build_digest:
                result = post_write_processor._maintenance(
                    vault,
                    "note.md",
                    "2026-08-04",
                    snapshot_result=snapshot,
                    policy_status=snapshot.policy_status,
                )

            self.assertEqual(result["snapshot_digest"], "e" * 64)
            self.assertEqual(build_digest.call_args.kwargs["snapshot_result"], snapshot)


if __name__ == "__main__":
    unittest.main()
