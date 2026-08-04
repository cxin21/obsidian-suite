import hashlib
import os
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "hooks", "lib"))

import policy
import snapshot_service
import vault_context


class SnapshotServiceTest(unittest.TestCase):
    def setUp(self):
        snapshot_service.clear_cache()
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = os.path.join(self._tmp.name, "vault")
        os.makedirs(os.path.join(self.vault, ".obsidian"))
        self.context = vault_context.VaultContext(
            vault_id="vault-snapshot-test",
            root_abs=self.vault,
            root_canonical=os.path.realpath(self.vault),
            configuration_source="test",
            configured=True,
            exists=True,
            is_reparse_free=True,
            ambiguity=(),
        )
        loaded = policy.load_policy(os.path.join(ROOT, "docs", "vault-policy.yaml"))
        self.contract = SimpleNamespace(
            policy=loaded,
            policy_digest=policy.policy_digest(loaded),
            policy_version=loaded["policy_version"],
            status="ready",
            errors=(),
            warnings=(),
        )

    def tearDown(self):
        snapshot_service.clear_cache()
        self._tmp.cleanup()

    def _write(self, relative, content):
        path = os.path.join(self.vault, *relative.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(content)
        return path

    def _budget(self, **overrides):
        values = {
            "max_files_scanned": 20,
            "max_bytes_read": 100000,
            "max_wall_time_ms": 5000,
            "max_result_items": 20,
        }
        values.update(overrides)
        return snapshot_service.SnapshotBudget(**values)

    def test_budget_is_enforced_and_result_is_partial(self):
        for index in range(4):
            self._write("10-Projects/note-" + str(index) + ".md", "note " + str(index))

        result = snapshot_service.get_snapshot(
            self.context,
            self.contract,
            self._budget(max_files_scanned=2),
        )

        self.assertEqual(result.status, "partial")
        self.assertLessEqual(result.files_scanned, 2)
        self.assertLessEqual(result.bytes_read, 100000)
        self.assertLessEqual(len(result.notes), 20)

    def test_unchanged_files_are_reused_without_rereading_content(self):
        first_path = self._write("note.md", "first")
        self._write("second.md", "second")
        first = snapshot_service.get_snapshot(self.context, self.contract, self._budget())
        second = snapshot_service.get_snapshot(self.context, self.contract, self._budget())

        self.assertEqual(first.status, "complete")
        self.assertEqual(second.status, "complete")
        self.assertEqual(second.bytes_read, 0)
        self.assertEqual(second.snapshot_digest, first.snapshot_digest)

        time.sleep(0.01)
        with open(first_path, "w", encoding="utf-8") as handle:
            handle.write("changed")
        changed = snapshot_service.get_snapshot(self.context, self.contract, self._budget())

        self.assertGreater(changed.bytes_read, 0)
        self.assertEqual(
            changed.notes["note.md"]["content_sha256"],
            hashlib.sha256(b"changed").hexdigest(),
        )

    def test_policy_identity_change_invalidates_cache(self):
        self._write("note.md", "content")
        first = snapshot_service.get_snapshot(self.context, self.contract, self._budget())
        changed_contract = SimpleNamespace(**vars(self.contract))
        changed_contract.policy_digest = "f" * 64
        second = snapshot_service.get_snapshot(self.context, changed_contract, self._budget())

        self.assertEqual(first.status, "complete")
        self.assertGreater(second.bytes_read, 0)

    def test_policy_status_change_invalidates_cache_even_when_digest_is_same(self):
        self._write("note.md", "content")
        first = self.contract
        first.status = "ready"
        initial = snapshot_service.get_snapshot(self.context, first, self._budget())
        changed_contract = SimpleNamespace(**vars(first))
        changed_contract.status = "projection_drift"
        changed_contract.errors = ("projection_drift:source",)
        changed = snapshot_service.get_snapshot(
            self.context,
            changed_contract,
            self._budget(),
        )

        self.assertEqual(initial.status, "complete")
        self.assertGreater(changed.bytes_read, 0)

    def test_evaluation_date_change_invalidates_cached_freshness(self):
        self._write("note.md", "content")
        with mock.patch.object(
            snapshot_service.time,
            "strftime",
            side_effect=["2026-08-04", "2026-08-05"],
        ):
            first = snapshot_service.get_snapshot(self.context, self.contract, self._budget())
            second = snapshot_service.get_snapshot(self.context, self.contract, self._budget())

        self.assertEqual(first.status, "complete")
        self.assertGreater(second.bytes_read, 0)

    def test_missing_context_is_failed_without_vault_io(self):
        context = SimpleNamespace(
            vault_id=None,
            root_abs=None,
            root_canonical=None,
            exists=False,
            is_reparse_free=False,
            ambiguity=("vault_not_configured",),
        )
        result = snapshot_service.get_snapshot(context, self.contract, self._budget())

        self.assertEqual(result.status, "failed")
        self.assertEqual(result.files_scanned, 0)
        self.assertEqual(result.bytes_read, 0)


if __name__ == "__main__":
    unittest.main()
