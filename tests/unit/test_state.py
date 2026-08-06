import json
import multiprocessing
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "hooks", "lib"))
import policy
import state
import transaction


MANIFEST_ID = "a" * 64


def _concurrent_consume_worker(state_dir, vault, target, barrier, results):
    os.environ["OBSIDIAN_VAULT_PATH"] = vault
    state.set_state_dir(state_dir)
    original_load = state.load_state
    first_load = [True]

    def synchronized_first_load():
        value = original_load()
        if first_load[0]:
            first_load[0] = False
            barrier.wait(timeout=10)
        return value

    state.load_state = synchronized_first_load
    try:
        results.put(state.has_capability("writing", target, "create"))
    except BaseException as exc:
        results.put("error:" + type(exc).__name__ + ":" + str(exc))


def _stale_writer_worker(state_dir, vault, loaded, proceed, results):
    os.environ["OBSIDIAN_VAULT_PATH"] = vault
    state.set_state_dir(state_dir)
    stale = state.load_state()
    loaded.set()
    if not proceed.wait(timeout=10):
        results.put("error:timeout")
        return
    stale["events"] = [{"event": "stale-writer"}]
    results.put(state.save_state(stale))


class StateTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = self._tmp.name
        self.state_dir = os.path.join(self.base, "state")
        self.vault = os.path.join(self.base, "vault")
        os.makedirs(os.path.join(self.vault, "00-Inbox", "unprocessed"))
        os.makedirs(os.path.join(self.vault, "20-Areas"))
        state.set_state_dir(self.state_dir)
        self._previous_vault = os.environ.get("OBSIDIAN_VAULT_PATH")
        self._previous_policy = os.environ.get("OBSIDIAN_POLICY_PATH")
        os.environ["OBSIDIAN_VAULT_PATH"] = self.vault

    def tearDown(self):
        if self._previous_vault is None:
            os.environ.pop("OBSIDIAN_VAULT_PATH", None)
        else:
            os.environ["OBSIDIAN_VAULT_PATH"] = self._previous_vault
        if self._previous_policy is None:
            os.environ.pop("OBSIDIAN_POLICY_PATH", None)
        else:
            os.environ["OBSIDIAN_POLICY_PATH"] = self._previous_policy
        self._tmp.cleanup()

    def _path(self, relative):
        return os.path.join(self.vault, *relative.split("/"))

    def _write_policy(self, contract):
        path = os.path.join(self.base, "vault-policy.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(contract, handle)
        os.environ["OBSIDIAN_POLICY_PATH"] = path

    def _accept_create(self, capability, relative="20-Areas/accepted.md", policy_version=None):
        if policy_version is None:
            policy_version = policy.load_policy(self.vault)["policy_version"]
        manifest = transaction.build_manifest(
            self.vault,
            [
                {
                    "operation_id": capability + "-create",
                    "type": "create",
                    "source": None,
                    "target": relative,
                    "content": "accepted content\n",
                }
            ],
            policy_version,
            "shared_known",
            1.0,
        )
        accepted = state.accept_manifest(manifest, capability)
        return manifest, accepted

    def test_writing_capability_allows_one_new_inbox_capture(self):
        target = self._path("00-Inbox/unprocessed/new.md")
        record = state.drop_capability("writing")

        self.assertEqual(record["capability"], "writing")
        self.assertTrue(state.has_capability("writing", target, "create"))
        self.assertFalse(state.has_capability("writing", target, "create"))

    def test_writing_capability_denies_edit_without_consuming_capture(self):
        state.drop_capability("writing")

        self.assertFalse(
            state.has_capability(
                "writing", self._path("00-Inbox/unprocessed/existing.md"), "edit"
            )
        )
        self.assertTrue(
            state.has_capability(
                "writing", self._path("00-Inbox/unprocessed/new.md"), "create"
            )
        )

    def test_writing_capability_can_be_bound_to_one_target_and_policy_identity(self):
        first = self._path("00-Inbox/unprocessed/first.md")
        second = self._path("00-Inbox/unprocessed/second.md")
        record = state.drop_capability("writing", allowed_targets=[first])

        self.assertEqual(record["allowed_targets"], [state._normalize_path(first)])
        self.assertRegex(record["vault_id"], r"^vault-[0-9a-f]{16}$")
        self.assertRegex(record["policy_digest"], r"^[0-9a-f]{64}$")
        self.assertFalse(state.has_capability("writing", second, "create"))
        self.assertTrue(state.has_capability("writing", first, "create"))
    def test_writing_capability_bound_to_explicit_formal_target_creates_there_once(self):
        target = self._path("10-Projects/alpha/explicit.md")
        other = self._path("10-Projects/alpha/other.md")
        record = state.drop_capability("writing", allowed_targets=[target])

        self.assertTrue(record["target_bound"])
        self.assertFalse(state.has_capability("writing", other, "create"))
        self.assertTrue(state.has_capability("writing", target, "create"))
        self.assertFalse(state.has_capability("writing", target, "create"))

    def test_writing_capability_unbound_still_denies_formal_directory_create(self):
        state.drop_capability("writing")

        self.assertFalse(
            state.has_capability("writing", self._path("20-Areas/formal.md"), "create")
        )
        self.assertTrue(
            state.has_capability(
                "writing", self._path("00-Inbox/unprocessed/new.md"), "create"
            )
        )

    def test_lifecycle_capability_requires_manifest(self):
        with self.assertRaisesRegex(ValueError, "manifest_required"):
            state.drop_capability(
                "lifecycle", allowed_targets=[self._path("20-Areas/x.md")]
            )

    def test_arbitrary_valid_manifest_id_is_not_accepted(self):
        with self.assertRaisesRegex(ValueError, "manifest_not_accepted"):
            state.drop_capability(
                "lifecycle", MANIFEST_ID, [self._path("20-Areas/forged.md")]
            )

    def test_accept_manifest_binds_current_policy_digest_and_derived_targets(self):
        manifest, accepted = self._accept_create("lifecycle")

        self.assertEqual(accepted["manifest_id"], manifest["manifest_id"])
        self.assertEqual(accepted["policy_digest"], manifest["policy_digest"])
        self.assertEqual(accepted["targets"], [state._normalize_path(self._path("20-Areas/accepted.md"))])
        self.assertEqual(
            accepted["target_bindings"][accepted["targets"][0]]["operation"],
            "create",
        )

    def test_accept_manifest_rejects_noncurrent_policy_version(self):
        current = policy.load_policy(self.vault)["policy_version"]
        manifest = transaction.build_manifest(
            self.vault,
            [
                {
                    "operation_id": "stale-policy",
                    "type": "create",
                    "source": None,
                    "target": "20-Areas/stale.md",
                    "content": "stale\n",
                }
            ],
            current + 1,
            "shared_known",
            1.0,
        )

        with self.assertRaisesRegex(ValueError, "manifest_policy_mismatch"):
            state.accept_manifest(manifest, "lifecycle")

    def test_accept_manifest_rejects_same_version_policy_content_drift(self):
        contract = policy.load_policy(self.vault)
        self._write_policy(contract)
        manifest = transaction.build_manifest(
            self.vault,
            [
                {
                    "operation_id": "same-version-drift",
                    "type": "create",
                    "source": None,
                    "target": "20-Areas/stale-content.md",
                    "content": "stale content\n",
                }
            ],
            contract["policy_version"],
            "shared_known",
            1.0,
        )
        drifted = json.loads(json.dumps(contract))
        drifted["routing"]["confidence_threshold"] = 0.123456
        self._write_policy(drifted)

        with self.assertRaisesRegex(ValueError, "manifest_policy_mismatch"):
            state.accept_manifest(manifest, "lifecycle")

    def test_manifest_consumption_rejects_same_version_policy_content_drift(self):
        contract = policy.load_policy(self.vault)
        self._write_policy(contract)
        manifest, _ = self._accept_create("lifecycle")
        target = self._path("20-Areas/accepted.md")
        state.drop_capability("lifecycle", manifest["manifest_id"], [target])
        drifted = json.loads(json.dumps(contract))
        drifted["routing"]["confidence_threshold"] = 0.123456
        self._write_policy(drifted)

        self.assertFalse(state.has_capability("lifecycle", target, "create"))

    def test_drop_rejects_targets_not_in_accepted_manifest(self):
        manifest, _ = self._accept_create("lifecycle")

        with self.assertRaisesRegex(ValueError, "accepted_target_mismatch"):
            state.drop_capability(
                "lifecycle",
                manifest["manifest_id"],
                [self._path("20-Areas/not-in-manifest.md")],
            )

    def test_lifecycle_capability_allows_only_accepted_target_once(self):
        manifest, _ = self._accept_create("lifecycle")
        target = self._path("20-Areas/accepted.md")
        state.drop_capability("lifecycle", manifest["manifest_id"], [target])

        self.assertFalse(
            state.has_capability("lifecycle", self._path("20-Areas/other.md"), "create")
        )
        self.assertTrue(state.has_capability("lifecycle", target, "create"))
        self.assertFalse(state.has_capability("lifecycle", target, "create"))

    def test_create_manifest_does_not_authorize_edit_after_target_appears(self):
        manifest, _ = self._accept_create("lifecycle")
        target = self._path("20-Areas/accepted.md")
        with open(target, "w", encoding="utf-8") as handle:
            handle.write("external content\n")
        state.drop_capability("lifecycle", manifest["manifest_id"], [target])

        self.assertFalse(state.has_capability("lifecycle", target, "edit"))

    def test_link_capability_is_target_restricted(self):
        manifest, _ = self._accept_create("link", "index.md")
        target = self._path("index.md")
        state.drop_capability("link", manifest["manifest_id"], [target])

        self.assertFalse(state.has_capability("link", self._path("other.md"), "create"))
        self.assertTrue(state.has_capability("link", target, "create"))

    def test_rollback_capability_is_target_restricted(self):
        manifest, _ = self._accept_create("rollback", "restored.md")
        target = self._path("restored.md")
        state.drop_capability("rollback", manifest["manifest_id"], [target])

        self.assertFalse(
            state.has_capability("rollback", self._path("not-in-manifest.md"), "create")
        )
        self.assertTrue(state.has_capability("rollback", target, "create"))

    def test_forged_manifest_id_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "invalid_manifest_id"):
            state.drop_capability(
                "lifecycle", "not-a-manifest", [self._path("20-Areas/x.md")]
            )

    def test_tampered_valid_shape_manifest_id_does_not_authorize(self):
        manifest, _ = self._accept_create("lifecycle")
        target = self._path("20-Areas/accepted.md")
        state.drop_capability("lifecycle", manifest["manifest_id"], [target])
        value = state.load_state()
        value["capabilities"][0]["manifest_id"] = "b" * 64
        state.save_state(value)

        self.assertFalse(state.has_capability("lifecycle", target, "create"))

    def test_capability_is_bound_to_vault_configuration_at_drop(self):
        state.drop_capability("writing")
        other_vault = os.path.join(self.base, "other-vault")
        os.makedirs(os.path.join(other_vault, "00-Inbox", "unprocessed"))
        os.environ["OBSIDIAN_VAULT_PATH"] = other_vault

        self.assertFalse(
            state.has_capability(
                "writing",
                os.path.join(other_vault, "00-Inbox", "unprocessed", "new.md"),
                "create",
            )
        )

    def test_legacy_marker_only_authorizes_one_inbox_capture(self):
        state.save_state({"skill_marker_at": time.time(), "writes": [], "events": []})

        self.assertFalse(
            state.has_capability(
                "writing", self._path("20-Areas/formal.md"), "create"
            )
        )
        self.assertTrue(
            state.has_capability(
                "writing", self._path("00-Inbox/unprocessed/legacy.md"), "create"
            )
        )
        self.assertFalse(
            state.has_capability(
                "writing", self._path("00-Inbox/unprocessed/second.md"), "create"
            )
        )

    def test_one_shot_capability_has_only_one_concurrent_winner(self):
        targets = [
            self._path("00-Inbox/unprocessed/concurrent-a.md"),
            self._path("00-Inbox/unprocessed/concurrent-b.md"),
        ]
        state.drop_capability("writing")
        context = multiprocessing.get_context("spawn")
        barrier = context.Barrier(2)
        results = context.Queue()
        processes = [
            context.Process(
                target=_concurrent_consume_worker,
                args=(self.state_dir, self.vault, target, barrier, results),
            )
            for target in targets
        ]
        for process in processes:
            process.start()
        for process in processes:
            process.join(15)
            self.assertFalse(process.is_alive(), "concurrent consumer did not terminate")
            self.assertEqual(process.exitcode, 0)
        outcomes = [results.get(timeout=2), results.get(timeout=2)]

        self.assertEqual(outcomes.count(True), 1, outcomes)
        self.assertEqual(outcomes.count(False), 1, outcomes)

    def test_cross_process_stale_writer_cannot_resurrect_consumed_capability(self):
        first_target = self._path("00-Inbox/unprocessed/first.md")
        second_target = self._path("00-Inbox/unprocessed/second.md")
        state.drop_capability("writing")
        context = multiprocessing.get_context("spawn")
        loaded = context.Event()
        proceed = context.Event()
        results = context.Queue()
        process = context.Process(
            target=_stale_writer_worker,
            args=(self.state_dir, self.vault, loaded, proceed, results),
        )
        process.start()
        self.assertTrue(loaded.wait(timeout=10), "stale writer did not load state")

        self.assertTrue(state.has_capability("writing", first_target, "create"))
        proceed.set()
        process.join(15)
        self.assertFalse(process.is_alive(), "stale writer did not terminate")
        self.assertEqual(process.exitcode, 0)

        self.assertFalse(results.get(timeout=2))
        self.assertFalse(state.has_capability("writing", second_target, "create"))

    def test_corrupt_state_fails_closed(self):
        os.makedirs(self.state_dir, exist_ok=True)
        with open(state._state_file(), "w", encoding="utf-8") as handle:
            handle.write("{broken json")

        self.assertFalse(
            state.has_capability(
                "writing", self._path("00-Inbox/unprocessed/new.md"), "create"
            )
        )

    def test_log_bypass_records_structured_event(self):
        target = self._path("20-Areas/x.md")
        self.assertIsNone(state.log_bypass("emergency repair", target, "operator"))

        event = state.load_state()["events"][-1]
        self.assertEqual(event["event"], "bypass")
        self.assertEqual(event["reason"], "emergency repair")
        self.assertEqual(event["target"], target)
        self.assertEqual(event["actor"], "operator")
        self.assertIsInstance(event["at"], float)

    def test_bypass_refuses_to_be_silent_when_event_cannot_be_persisted(self):
        blocked_state_dir = os.path.join(self.base, "not-a-directory")
        with open(blocked_state_dir, "w", encoding="utf-8") as handle:
            handle.write("blocked")
        state.set_state_dir(blocked_state_dir)

        with self.assertRaisesRegex(OSError, "event_log_failed"):
            state.log_bypass("emergency repair", self._path("x.md"), "operator")

    def test_log_write_bounded(self):
        for i in range(250):
            state.log_write(f"note-{i}.md")
        data = state.load_state()
        self.assertEqual(len(data["writes"]), 200)
        self.assertEqual(data["writes"][-1]["path"], "note-249.md")

    def test_save_load_roundtrip(self):
        self.assertTrue(state.save_state({"writes": [], "events": [], "capabilities": []}))
        self.assertEqual(state.load_state()["writes"], [])

    def test_legacy_marker_status_remains_readable(self):
        state.save_state({"skill_marker_at": time.time(), "writes": []})
        self.assertTrue(state.has_valid_skill_marker())


    def test_find_dropped_manifest_capability_returns_matching_record(self):
        manifest, _ = self._accept_create("lifecycle")
        target = self._path("20-Areas/accepted.md")
        dropped = state.drop_capability("lifecycle", manifest["manifest_id"], [target])

        record = state.find_dropped_manifest_capability(manifest["manifest_id"])

        self.assertIsNotNone(record)
        self.assertEqual(record["capability"], "lifecycle")
        self.assertEqual(record["manifest_id"], manifest["manifest_id"])
        self.assertEqual(record["hmac_sha256"], dropped["hmac_sha256"])

    def test_find_dropped_manifest_capability_returns_none_when_absent(self):
        self.assertIsNone(state.find_dropped_manifest_capability("a" * 64))

    def test_consume_manifest_capability_removes_entire_record(self):
        manifest, _ = self._accept_create("lifecycle", relative="20-Areas/first.md")
        target = self._path("20-Areas/first.md")
        state.drop_capability("lifecycle", manifest["manifest_id"], [target])

        state.consume_manifest_capability(manifest["manifest_id"])

        self.assertIsNone(state.find_dropped_manifest_capability(manifest["manifest_id"]))
        self.assertFalse(state.has_capability("lifecycle", target, "create"))

    def test_consume_manifest_capability_rejects_unknown_manifest(self):
        with self.assertRaisesRegex(ValueError, "capability_not_dropped"):
            state.consume_manifest_capability("a" * 64)

    def test_consume_manifest_capability_is_idempotent_after_consumption(self):
        manifest, _ = self._accept_create("lifecycle")
        target = self._path("20-Areas/accepted.md")
        state.drop_capability("lifecycle", manifest["manifest_id"], [target])
        state.consume_manifest_capability(manifest["manifest_id"])

        with self.assertRaisesRegex(ValueError, "capability_not_dropped"):
            state.consume_manifest_capability(manifest["manifest_id"])

if __name__ == "__main__":
    unittest.main()
