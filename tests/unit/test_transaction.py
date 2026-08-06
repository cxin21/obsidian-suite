import copy
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
sys.path.insert(0, os.path.join(ROOT, "hooks", "lib"))

import transaction


def sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class TransactionTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = self._tmp.name
        self._previous_state_dir = os.environ.get("OBSIDIAN_SUITE_STATE_DIR")
        self.state_dir = os.path.join(self.base, "state")
        os.environ["OBSIDIAN_SUITE_STATE_DIR"] = self.state_dir
        self.vault = os.path.join(self.base, "vault")
        os.makedirs(os.path.join(self.vault, "nested", "notes"))
        os.makedirs(os.path.join(self.vault, "archive"))
        self._write("nested/notes/edit.md", "before edit\n")
        self._write("nested/notes/move.md", "move me\n")
        self._write("archive/restore.md", "restored body\n")
        self._write("nested/notes/restore.md", "old restored body\n")

    def tearDown(self):
        if self._previous_state_dir is None:
            os.environ.pop("OBSIDIAN_SUITE_STATE_DIR", None)
        else:
            os.environ["OBSIDIAN_SUITE_STATE_DIR"] = self._previous_state_dir
        self._tmp.cleanup()

    def _path(self, relative):
        return os.path.join(self.vault, *relative.split("/"))

    def _write(self, relative, content):
        path = self._path(relative)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)

    def _read(self, relative):
        with open(self._path(relative), encoding="utf-8", newline="") as handle:
            return handle.read()

    def _backup(self, name="transaction-backup"):
        return os.path.join(self.base, name)

    def _operations(self):
        return [
            {
                "operation_id": "40-restore",
                "type": "restore",
                "source": "archive/restore.md",
                "target": "nested/notes/restore.md",
            },
            {
                "operation_id": "20-edit",
                "type": "edit",
                "source": "nested\\notes\\edit.md",
                "target": "nested/notes/edit.md",
                "content": "after edit\n",
            },
            {
                "operation_id": "10-create",
                "type": "create",
                "source": None,
                "target": "nested/notes/created.md",
                "content": "created body\n",
            },
            {
                "operation_id": "30-move",
                "type": "move",
                "source": "nested/notes/move.md",
                "target": "nested/moved.md",
            },
        ]

    def test_build_manifest_canonicalizes_sorts_and_records_exact_hashes(self):
        manifest = transaction.build_manifest(
            self.vault, self._operations(), 1, "shared_known", 0.91
        )

        self.assertEqual(
            [operation["operation_id"] for operation in manifest["operations"]],
            ["10-create", "20-edit", "30-move", "40-restore"],
        )
        self.assertEqual(
            set(manifest),
            {
                "manifest_id",
                "created",
                "policy_digest",
                "quadrant",
                "confidence",
                "operations",
                "preflight",
                "audit",
            },
        )
        create, edit, move, restore = manifest["operations"]
        self.assertIsNone(create["source"])
        self.assertIsNone(create["expected_sha256"])
        self.assertEqual(create["content_sha256"], sha256("created body\n"))
        self.assertEqual(edit["source"], "nested/notes/edit.md")
        self.assertEqual(edit["expected_sha256"], sha256("before edit\n"))
        self.assertEqual(edit["content_sha256"], sha256("after edit\n"))
        self.assertEqual(move["expected_sha256"], sha256("move me\n"))
        self.assertNotIn("content_sha256", move)
        self.assertEqual(restore["expected_sha256"], sha256("restored body\n"))
        self.assertEqual(restore["content_sha256"], sha256("restored body\n"))
        self.assertEqual(manifest["preflight"]["policy_version"], 1)
        self.assertEqual(manifest["audit"][0]["event"], "proposed")
        json.dumps(manifest)

    def test_apply_verify_and_rollback_restore_every_preimage(self):
        manifest = transaction.build_manifest(
            self.vault, self._operations(), 1, "shared_known", 0.91
        )
        backup = self._backup()

        applied = transaction.apply_manifest(self.vault, manifest, backup)

        self.assertEqual(self._read("nested/notes/created.md"), "created body\n")
        self.assertEqual(self._read("nested/notes/edit.md"), "after edit\n")
        self.assertFalse(os.path.exists(self._path("nested/notes/move.md")))
        self.assertEqual(self._read("nested/moved.md"), "move me\n")
        self.assertEqual(self._read("nested/notes/restore.md"), "restored body\n")
        self.assertEqual(self._read("archive/restore.md"), "restored body\n")
        self.assertEqual(applied["audit"][-1]["event"], "applied")
        self.assertEqual(
            [operation["operation_id"] for operation in applied["operations"]],
            ["10-create", "20-edit", "30-move", "40-restore"],
        )
        for operation in applied["operations"]:
            self.assertEqual(len(operation["post_sha256"]), 64)
        self.assertEqual(transaction.verify_manifest(self.vault, applied)["ok"], True)

        rolled_back = transaction.rollback_manifest(self.vault, backup)

        self.assertEqual(rolled_back["status"], "rolled_back")
        self.assertFalse(os.path.exists(self._path("nested/notes/created.md")))
        self.assertEqual(self._read("nested/notes/edit.md"), "before edit\n")
        self.assertEqual(self._read("nested/notes/move.md"), "move me\n")
        self.assertFalse(os.path.exists(self._path("nested/moved.md")))
        self.assertEqual(self._read("nested/notes/restore.md"), "old restored body\n")
        self.assertEqual(self._read("archive/restore.md"), "restored body\n")
        self.assertFalse(
            any(name.startswith(".transaction-") for name in os.listdir(self._path("nested/notes")))
        )

    def test_apply_move_creates_missing_target_parent_directory(self):
        manifest = transaction.build_manifest(
            self.vault,
            [
                {
                    "operation_id": "10-move",
                    "type": "move",
                    "source": "nested/notes/move.md",
                    "target": "deep/new-parent/moved.md",
                }
            ],
            1,
            "shared_known",
            0.91,
        )
        backup = self._backup()

        applied = transaction.apply_manifest(self.vault, manifest, backup)

        self.assertFalse(os.path.exists(self._path("nested/notes/move.md")))
        self.assertEqual(self._read("deep/new-parent/moved.md"), "move me\n")
        self.assertEqual(applied["audit"][-1]["event"], "applied")
        self.assertEqual(transaction.verify_manifest(self.vault, applied)["ok"], True)

        rolled_back = transaction.rollback_manifest(self.vault, backup)

        self.assertEqual(rolled_back["status"], "rolled_back")
        self.assertEqual(self._read("nested/notes/move.md"), "move me\n")
        self.assertFalse(os.path.exists(self._path("deep/new-parent/moved.md")))

    def test_manifest_files_are_created_once_and_never_rewritten(self):
        manifest = transaction.build_manifest(
            self.vault, self._operations(), 1, "shared_known", 0.91
        )
        backup = self._backup()
        applied = transaction.apply_manifest(self.vault, manifest, backup)
        manifest_path = os.path.join(backup, "manifest.json")
        applied_path = os.path.join(backup, "applied.json")
        with open(manifest_path, "rb") as handle:
            original_manifest = handle.read()
        with open(applied_path, "rb") as handle:
            original_applied = handle.read()
        self.assertEqual(json.loads(original_manifest), manifest)
        self.assertEqual(json.loads(original_applied), applied)

        transaction.rollback_manifest(self.vault, backup)

        with open(manifest_path, "rb") as handle:
            self.assertEqual(handle.read(), original_manifest)
        with open(applied_path, "rb") as handle:
            self.assertEqual(handle.read(), original_applied)
        self.assertTrue(os.path.isfile(os.path.join(backup, "rolled-back.json")))

    def test_rejects_delete_and_duplicate_operation_ids(self):
        with self.assertRaisesRegex(ValueError, "unsupported_operation:delete"):
            transaction.build_manifest(
                self.vault,
                [{"operation_id": "x", "type": "delete", "source": "nested/notes/edit.md", "target": None}],
                1,
                "shared_known",
                1.0,
            )
        duplicate = self._operations()[:2]
        duplicate[1]["operation_id"] = duplicate[0]["operation_id"]
        with self.assertRaisesRegex(ValueError, "duplicate_operation_id"):
            transaction.build_manifest(self.vault, duplicate, 1, "shared_known", 1.0)

    def test_rejects_traversal_and_absolute_paths_for_source_and_target(self):
        cases = [
            ("../outside.md", "nested/notes/edit.md"),
            ("..\\outside.md", "nested/notes/edit.md"),
            ("nested/notes/edit.md", "../outside.md"),
            ("nested/notes/edit.md", "C:\\outside.md"),
            ("nested/notes/edit.md", "/outside.md"),
            ("nested/notes/edit.md", "\\\\server\\share\\outside.md"),
        ]
        for source, target in cases:
            with self.subTest(source=source, target=target):
                operation = {
                    "operation_id": "unsafe",
                    "type": "move",
                    "source": source,
                    "target": target,
                }
                with self.assertRaisesRegex(ValueError, "unsafe_path"):
                    transaction.build_manifest(self.vault, [operation], 1, "shared_known", 1.0)

    def test_rejects_symlink_components_when_platform_permits(self):
        outside = os.path.join(self.base, "outside")
        os.makedirs(outside)
        outside_file = os.path.join(outside, "note.md")
        with open(outside_file, "w", encoding="utf-8") as handle:
            handle.write("outside\n")
        link = self._path("linked")
        try:
            os.symlink(outside, link, target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            self.skipTest("directory symlinks unavailable: " + str(exc))

        with self.assertRaisesRegex(ValueError, "reparse_point"):
            transaction.build_manifest(
                self.vault,
                [{"operation_id": "link", "type": "move", "source": "linked/note.md", "target": "safe.md"}],
                1,
                "shared_known",
                1.0,
            )

    @unittest.skipUnless(os.name == "nt", "junctions are a Windows reparse-point fixture")
    def test_rejects_junction_components_when_platform_permits(self):
        outside = os.path.join(self.base, "junction-target")
        os.makedirs(outside)
        with open(os.path.join(outside, "note.md"), "w", encoding="utf-8") as handle:
            handle.write("outside\n")
        junction = self._path("junction")
        created = subprocess.run(
            ["cmd", "/c", "mklink", "/J", junction, outside],
            capture_output=True,
            text=True,
        )
        if created.returncode != 0:
            self.skipTest("junctions unavailable: " + created.stderr.strip())
        try:
            with self.assertRaisesRegex(ValueError, "reparse_point"):
                transaction.build_manifest(
                    self.vault,
                    [{"operation_id": "junction", "type": "move", "source": "junction/note.md", "target": "safe.md"}],
                    1,
                    "shared_known",
                    1.0,
                )
        finally:
            os.rmdir(junction)

    @unittest.skipUnless(os.name == "nt", "junctions are a Windows reparse-point fixture")
    def test_rejects_a_vault_root_below_a_junction_when_platform_permits(self):
        physical = os.path.join(self.base, "physical")
        physical_vault = os.path.join(physical, "vault")
        os.makedirs(physical_vault)
        junction = os.path.join(self.base, "root-junction")
        created = subprocess.run(
            ["cmd", "/c", "mklink", "/J", junction, physical],
            capture_output=True,
            text=True,
        )
        if created.returncode != 0:
            self.skipTest("junctions unavailable: " + created.stderr.strip())
        try:
            with self.assertRaisesRegex(ValueError, "reparse_point"):
                transaction.build_manifest(
                    os.path.join(junction, "vault"),
                    [{"operation_id": "create", "type": "create", "source": None, "target": "note.md", "content": "x"}],
                    1,
                    "shared_known",
                    1.0,
                )
        finally:
            os.rmdir(junction)

    def test_apply_rejects_source_drift_before_any_mutation(self):
        manifest = transaction.build_manifest(
            self.vault, self._operations(), 1, "shared_known", 0.91
        )
        self._write("nested/notes/edit.md", "drifted\n")
        backup = self._backup()

        with self.assertRaisesRegex(ValueError, "source_drift:20-edit"):
            transaction.apply_manifest(self.vault, manifest, backup)

        self.assertFalse(os.path.exists(backup))
        self.assertFalse(os.path.exists(self._path("nested/notes/created.md")))
        self.assertEqual(self._read("nested/notes/move.md"), "move me\n")

    def test_apply_rejects_target_drift_and_tampered_manifest(self):
        one_create = [self._operations()[2]]
        manifest = transaction.build_manifest(self.vault, one_create, 1, "shared_known", 0.91)
        self._write("nested/notes/created.md", "appeared later\n")
        with self.assertRaisesRegex(ValueError, "target_drift:10-create"):
            transaction.apply_manifest(self.vault, manifest, self._backup("target-drift"))

        manifest = transaction.build_manifest(
            self.vault, [self._operations()[1]], 1, "shared_known", 0.91
        )
        manifest["confidence"] = 0.01
        with self.assertRaisesRegex(ValueError, "manifest_digest_mismatch"):
            transaction.apply_manifest(self.vault, manifest, self._backup("tampered"))

    def test_verify_reports_post_image_drift_without_mutating_files(self):
        manifest = transaction.build_manifest(
            self.vault, [self._operations()[1]], 1, "shared_known", 0.91
        )
        applied = transaction.apply_manifest(self.vault, manifest, self._backup())
        self._write("nested/notes/edit.md", "unexpected\n")

        result = transaction.verify_manifest(self.vault, applied)

        self.assertFalse(result["ok"])
        self.assertEqual(result["errors"], ["post_image_drift:20-edit"])
        self.assertEqual(self._read("nested/notes/edit.md"), "unexpected\n")

    def test_rollback_refuses_unexpected_post_image_drift(self):
        manifest = transaction.build_manifest(
            self.vault, [self._operations()[1]], 1, "shared_known", 0.91
        )
        backup = self._backup()
        transaction.apply_manifest(self.vault, manifest, backup)
        self._write("nested/notes/edit.md", "unexpected\n")

        with self.assertRaisesRegex(ValueError, "rollback_refused:post_image_drift:20-edit"):
            transaction.rollback_manifest(self.vault, backup)

        self.assertEqual(self._read("nested/notes/edit.md"), "unexpected\n")
        self.assertFalse(os.path.exists(os.path.join(backup, "rolled-back.json")))

    def test_failed_apply_can_rollback_completed_operations_from_immutable_backup(self):
        self._write("nested/notes/second.md", "second before\n")
        operations = [
            {
                "operation_id": "10-first",
                "type": "edit",
                "source": "nested/notes/edit.md",
                "target": "nested/notes/edit.md",
                "content": "first after\n",
            },
            {
                "operation_id": "20-second",
                "type": "edit",
                "source": "nested/notes/second.md",
                "target": "nested/notes/second.md",
                "content": "second after\n",
            },
        ]
        manifest = transaction.build_manifest(self.vault, operations, 1, "shared_known", 0.91)
        backup = self._backup()
        second_path = self._path("nested/notes/second.md")
        real_install = transaction._install_bytes_noclobber

        def fail_second_mutation(path, content, safety_root, error):
            if os.path.normcase(path) == os.path.normcase(second_path):
                raise OSError("injected write failure")
            return real_install(path, content, safety_root, error)

        with mock.patch.object(transaction, "_install_bytes_noclobber", side_effect=fail_second_mutation):
            with self.assertRaisesRegex(OSError, "injected write failure"):
                transaction.apply_manifest(self.vault, manifest, backup)

        self.assertEqual(self._read("nested/notes/edit.md"), "first after\n")
        self.assertEqual(self._read("nested/notes/second.md"), "second before\n")
        self.assertFalse(os.path.exists(os.path.join(backup, "applied.json")))

        result = transaction.rollback_manifest(self.vault, backup)

        self.assertEqual(result["status"], "rolled_back")
        self.assertEqual(result["recovered_from"], "partial_apply")
        self.assertEqual(self._read("nested/notes/edit.md"), "before edit\n")
        self.assertEqual(self._read("nested/notes/second.md"), "second before\n")

    def test_rollback_refuses_a_self_consistent_but_unregistered_sibling_backup(self):
        operation = {
            "operation_id": "forged-create",
            "type": "create",
            "source": None,
            "target": "nested/notes/victim.md",
            "content": "victim content\n",
        }
        manifest = transaction.build_manifest(self.vault, [operation], 1, "shared_known", 1.0)
        self._write("nested/notes/victim.md", "victim content\n")
        applied = copy.deepcopy(manifest)
        applied["operations"][0]["backup_file"] = None
        applied["operations"][0]["post_sha256"] = sha256("victim content\n")
        applied["audit"].append({"event": "applied", "created": "2026-08-03T00:00:00Z"})
        applied["applied_digest"] = transaction._sha256_json(applied)
        backup = self._backup("forged-backup")
        os.mkdir(backup)
        os.mkdir(os.path.join(backup, "files"))
        forged_payload = {
            "version": 1,
            "root": os.path.normcase(self.vault),
            "backup": os.path.normcase(backup),
            "manifest_id": manifest["manifest_id"],
            "token": "a" * 64,
            "created": "2026-08-03T00:00:00Z",
        }
        forged_marker = dict(forged_payload)
        forged_marker["binding_digest"] = transaction._sha256_json(forged_payload)
        for name, value in (("manifest.json", manifest), ("applied.json", applied)):
            with open(os.path.join(backup, name), "w", encoding="utf-8") as handle:
                json.dump(value, handle)
        with open(os.path.join(backup, "provenance.json"), "w", encoding="utf-8") as handle:
            json.dump(forged_marker, handle)
        root_identity = hashlib.sha256(os.path.normcase(self.vault).encode("utf-8")).hexdigest()[:16]
        forged_adjacent_registry = os.path.join(
            self.base, ".obsidian-suite-transactions-" + root_identity + ".jsonl"
        )
        with open(forged_adjacent_registry, "w", encoding="utf-8") as handle:
            handle.write(json.dumps({"event": "registered", "binding": forged_marker}) + "\n")

        with self.assertRaisesRegex(ValueError, "untrusted_backup"):
            transaction.rollback_manifest(self.vault, backup)

        self.assertEqual(self._read("nested/notes/victim.md"), "victim content\n")

    def test_rollback_rejects_applied_tampering_even_when_old_digest_is_recomputed(self):
        manifest = transaction.build_manifest(
            self.vault, [self._operations()[1]], 1, "shared_known", 1.0
        )
        backup = self._backup("tampered-applied")
        transaction.apply_manifest(self.vault, manifest, backup)
        self._write("nested/notes/edit.md", "external content\n")
        applied_path = os.path.join(backup, "applied.json")
        with open(applied_path, encoding="utf-8") as handle:
            applied = json.load(handle)
        applied["operations"][0]["post_sha256"] = sha256("external content\n")
        applied_hmac = applied.pop("applied_hmac_sha256", None)
        applied.pop("applied_digest", None)
        applied["applied_digest"] = transaction._sha256_json(applied)
        if applied_hmac is not None:
            applied["applied_hmac_sha256"] = applied_hmac
        with open(applied_path, "w", encoding="utf-8") as handle:
            json.dump(applied, handle)

        with self.assertRaisesRegex(ValueError, "applied_hmac_mismatch"):
            transaction.rollback_manifest(self.vault, backup)

        self.assertEqual(self._read("nested/notes/edit.md"), "external content\n")

    def test_rollback_refuses_forged_hmac_state_directory_inside_vault(self):
        operation = {
            "operation_id": "inside-state-forgery",
            "type": "create",
            "source": None,
            "target": "nested/notes/inside-state-victim.md",
            "content": "victim content\n",
        }
        manifest = transaction.build_manifest(self.vault, [operation], 1, "shared_known", 1.0)
        self._write("nested/notes/inside-state-victim.md", "victim content\n")
        attacker_state = self._path(".attacker-state")
        os.environ["OBSIDIAN_SUITE_STATE_DIR"] = attacker_state
        os.mkdir(attacker_state)
        attacker_key = b"K" * 32
        with open(os.path.join(attacker_state, "transaction-hmac.key"), "wb") as handle:
            handle.write(attacker_key)

        applied = copy.deepcopy(manifest)
        applied["operations"][0]["backup_file"] = None
        applied["operations"][0]["post_sha256"] = sha256("victim content\n")
        applied["audit"].append({"event": "applied", "created": "2026-08-03T00:00:00Z"})
        applied["applied_digest"] = transaction._sha256_json(applied)
        applied["applied_hmac_sha256"] = transaction._hmac_json(attacker_key, applied)
        backup = self._backup("inside-state-forged-backup")
        os.mkdir(backup)
        os.mkdir(os.path.join(backup, "files"))
        for name, value in (("manifest.json", manifest), ("applied.json", applied)):
            with open(os.path.join(backup, name), "w", encoding="utf-8") as handle:
                json.dump(value, handle)

        marker_payload = {
            "version": 2,
            "root": os.path.normcase(self.vault),
            "backup": os.path.normcase(backup),
            "manifest_id": manifest["manifest_id"],
            "token": "b" * 64,
            "created": "2026-08-03T00:00:00Z",
        }
        marker = dict(marker_payload)
        marker["hmac_sha256"] = transaction._hmac_json(attacker_key, marker_payload)
        with open(os.path.join(backup, "provenance.json"), "w", encoding="utf-8") as handle:
            json.dump(marker, handle)
        root_identity = hashlib.sha256(os.path.normcase(self.vault).encode("utf-8")).hexdigest()[:16]
        registry = os.path.join(attacker_state, "transactions-" + root_identity + ".jsonl")
        with open(registry, "w", encoding="utf-8") as handle:
            handle.write(json.dumps({"event": "registered", "binding": marker}) + "\n")

        with self.assertRaisesRegex(ValueError, "unsafe_state_dir"):
            transaction.rollback_manifest(self.vault, backup)

        self.assertEqual(self._read("nested/notes/inside-state-victim.md"), "victim content\n")

    def test_rollback_refuses_forged_hmac_state_directory_at_backup(self):
        operation = {
            "operation_id": "backup-state-forgery",
            "type": "create",
            "source": None,
            "target": "nested/notes/backup-state-victim.md",
            "content": "victim content\n",
        }
        manifest = transaction.build_manifest(self.vault, [operation], 1, "shared_known", 1.0)
        self._write("nested/notes/backup-state-victim.md", "victim content\n")
        backup = self._backup("backup-state-forged-backup")
        os.mkdir(backup)
        os.mkdir(os.path.join(backup, "files"))
        os.environ["OBSIDIAN_SUITE_STATE_DIR"] = backup
        attacker_key = b"K" * 32
        with open(os.path.join(backup, "transaction-hmac.key"), "wb") as handle:
            handle.write(attacker_key)

        applied = copy.deepcopy(manifest)
        applied["operations"][0]["backup_file"] = None
        applied["operations"][0]["post_sha256"] = sha256("victim content\n")
        applied["audit"].append({"event": "applied", "created": "2026-08-03T00:00:00Z"})
        applied["applied_digest"] = transaction._sha256_json(applied)
        applied["applied_hmac_sha256"] = transaction._hmac_json(attacker_key, applied)
        for name, value in (("manifest.json", manifest), ("applied.json", applied)):
            with open(os.path.join(backup, name), "w", encoding="utf-8") as handle:
                json.dump(value, handle)

        marker_payload = {
            "version": 2,
            "root": os.path.normcase(self.vault),
            "backup": os.path.normcase(backup),
            "manifest_id": manifest["manifest_id"],
            "token": "c" * 64,
            "created": "2026-08-03T00:00:00Z",
        }
        marker = dict(marker_payload)
        marker["hmac_sha256"] = transaction._hmac_json(attacker_key, marker_payload)
        with open(os.path.join(backup, "provenance.json"), "w", encoding="utf-8") as handle:
            json.dump(marker, handle)
        root_identity = hashlib.sha256(os.path.normcase(self.vault).encode("utf-8")).hexdigest()[:16]
        registry = os.path.join(backup, "transactions-" + root_identity + ".jsonl")
        with open(registry, "w", encoding="utf-8") as handle:
            handle.write(json.dumps({"event": "registered", "binding": marker}) + "\n")

        with self.assertRaisesRegex(ValueError, "unsafe_state_dir"):
            transaction.rollback_manifest(self.vault, backup)

        self.assertEqual(self._read("nested/notes/backup-state-victim.md"), "victim content\n")

    def test_apply_refuses_state_directory_inside_planned_backup_before_creation(self):
        operation = {
            "operation_id": "backup-state-apply",
            "type": "create",
            "source": None,
            "target": "nested/notes/backup-state-created.md",
            "content": "created content\n",
        }
        manifest = transaction.build_manifest(self.vault, [operation], 1, "shared_known", 1.0)
        backup = self._backup("planned-backup")
        os.environ["OBSIDIAN_SUITE_STATE_DIR"] = os.path.join(backup, "state")

        with self.assertRaisesRegex(ValueError, "unsafe_state_dir:inside_backup"):
            transaction.apply_manifest(self.vault, manifest, backup)

        self.assertFalse(os.path.lexists(backup))
        self.assertFalse(os.path.lexists(self._path("nested/notes/backup-state-created.md")))

    def test_rollback_rejects_hmac_authenticated_unknown_operation_type(self):
        manifest = transaction.build_manifest(
            self.vault, [self._operations()[1]], 1, "shared_known", 1.0
        )
        backup = self._backup("unknown-operation")
        transaction.apply_manifest(self.vault, manifest, backup)
        with open(os.path.join(self.state_dir, "transaction-hmac.key"), "rb") as handle:
            key = handle.read()

        manifest_path = os.path.join(backup, "manifest.json")
        with open(manifest_path, encoding="utf-8") as handle:
            forged_manifest = json.load(handle)
        forged_manifest["operations"][0]["type"] = "unknown"
        forged_manifest.pop("manifest_id")
        forged_manifest["manifest_id"] = transaction._sha256_json(forged_manifest)
        with open(manifest_path, "w", encoding="utf-8") as handle:
            json.dump(forged_manifest, handle)

        applied_path = os.path.join(backup, "applied.json")
        with open(applied_path, encoding="utf-8") as handle:
            forged_applied = json.load(handle)
        forged_applied["operations"][0]["type"] = "unknown"
        forged_applied["manifest_id"] = forged_manifest["manifest_id"]
        forged_applied.pop("applied_hmac_sha256")
        forged_applied.pop("applied_digest")
        forged_applied["applied_digest"] = transaction._sha256_json(forged_applied)
        forged_applied["applied_hmac_sha256"] = transaction._hmac_json(key, forged_applied)
        with open(applied_path, "w", encoding="utf-8") as handle:
            json.dump(forged_applied, handle)

        marker_path = os.path.join(backup, "provenance.json")
        with open(marker_path, encoding="utf-8") as handle:
            marker = json.load(handle)
        marker["manifest_id"] = forged_manifest["manifest_id"]
        marker.pop("hmac_sha256")
        marker["hmac_sha256"] = transaction._hmac_json(key, marker)
        with open(marker_path, "w", encoding="utf-8") as handle:
            json.dump(marker, handle)
        with open(transaction._registry_path(self.vault), "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"event": "registered", "binding": marker}) + "\n")

        with self.assertRaisesRegex(ValueError, "unsupported_operation:unknown"):
            transaction.rollback_manifest(self.vault, backup)

        self.assertEqual(self._read("nested/notes/edit.md"), "after edit\n")

    def test_apply_noclobber_preserves_target_injected_at_install_boundary(self):
        operation = {
            "operation_id": "create-race",
            "type": "create",
            "source": None,
            "target": "nested/notes/create-race.md",
            "content": "planned\n",
        }
        manifest = transaction.build_manifest(self.vault, [operation], 1, "shared_known", 1.0)
        target = self._path("nested/notes/create-race.md")
        real_link = os.link
        injected = {"done": False}

        def inject_before_link(source, destination, *args, **kwargs):
            if os.path.normcase(destination) == os.path.normcase(target) and not injected["done"]:
                injected["done"] = True
                self._write("nested/notes/create-race.md", "external content\n")
            return real_link(source, destination, *args, **kwargs)

        with mock.patch.object(transaction.os, "link", side_effect=inject_before_link):
            with self.assertRaisesRegex(ValueError, "target_drift:create-race"):
                transaction.apply_manifest(self.vault, manifest, self._backup("apply-race"))

        self.assertTrue(injected["done"])
        self.assertEqual(self._read("nested/notes/create-race.md"), "external content\n")

    def test_rollback_claim_preserves_replacement_injected_at_claim_boundary(self):
        operation = {
            "operation_id": "rollback-race",
            "type": "create",
            "source": None,
            "target": "nested/notes/rollback-race.md",
            "content": "transaction content\n",
        }
        manifest = transaction.build_manifest(self.vault, [operation], 1, "shared_known", 1.0)
        backup = self._backup("rollback-race")
        transaction.apply_manifest(self.vault, manifest, backup)
        target = self._path("nested/notes/rollback-race.md")
        real_replace = os.replace
        injected = {"done": False}

        def inject_before_claim(source, destination, *args, **kwargs):
            if os.path.normcase(source) == os.path.normcase(target) and not injected["done"]:
                injected["done"] = True
                os.unlink(target)
                self._write("nested/notes/rollback-race.md", "external content\n")
            return real_replace(source, destination, *args, **kwargs)

        with mock.patch.object(transaction.os, "replace", side_effect=inject_before_claim):
            with self.assertRaisesRegex(ValueError, "rollback_refused:post_image_drift:rollback-race"):
                transaction.rollback_manifest(self.vault, backup)

        self.assertTrue(injected["done"])
        self.assertEqual(self._read("nested/notes/rollback-race.md"), "external content\n")

    def test_apply_refuses_a_corrupt_provenance_registry_before_mutation(self):
        manifest = transaction.build_manifest(
            self.vault, [self._operations()[1]], 1, "shared_known", 1.0
        )
        with open(transaction._registry_path(self.vault), "w", encoding="utf-8") as handle:
            handle.write("{not-json\n")

        with self.assertRaisesRegex(ValueError, "untrusted_backup:invalid_registry"):
            transaction.apply_manifest(self.vault, manifest, self._backup("corrupt-registry"))

        self.assertEqual(self._read("nested/notes/edit.md"), "before edit\n")

    def test_apply_rechecks_create_edit_and_restore_targets_after_preflight(self):
        cases = [
            (
                "create",
                [{"operation_id": "create", "type": "create", "source": None, "target": "late-create.md", "content": "planned\n"}],
                "late-create.md",
            ),
            (
                "edit",
                [{"operation_id": "edit", "type": "edit", "source": "nested/notes/edit.md", "target": "nested/notes/edit.md", "content": "planned\n"}],
                "nested/notes/edit.md",
            ),
            (
                "restore",
                [{"operation_id": "restore", "type": "restore", "source": "archive/restore.md", "target": "nested/notes/restore.md"}],
                "nested/notes/restore.md",
            ),
        ]
        for name, operations, target in cases:
            with self.subTest(operation=name):
                if name == "create" and os.path.lexists(self._path(target)):
                    os.unlink(self._path(target))
                if name == "edit":
                    self._write(target, "before edit\n")
                if name == "restore":
                    self._write(target, "old restored body\n")
                manifest = transaction.build_manifest(self.vault, operations, 1, "shared_known", 1.0)
                real_preflight = transaction._preflight_apply

                def inject_late_target(root, proposal):
                    resolved = real_preflight(root, proposal)
                    self._write(target, "late drift\n")
                    return resolved

                with mock.patch.object(transaction, "_preflight_apply", side_effect=inject_late_target):
                    with self.assertRaisesRegex(ValueError, "target_drift:" + name):
                        transaction.apply_manifest(self.vault, manifest, self._backup("late-" + name))
                self.assertEqual(self._read(target), "late drift\n")

    def test_partial_rollback_refuses_a_non_prefix_postimage(self):
        operations = [
            {"operation_id": "10-first", "type": "create", "source": None, "target": "first.md", "content": "first\n"},
            {"operation_id": "20-second", "type": "create", "source": None, "target": "second.md", "content": "second\n"},
        ]
        manifest = transaction.build_manifest(self.vault, operations, 1, "shared_known", 1.0)
        backup = self._backup("non-prefix")
        first_path = self._path("first.md")
        real_install = transaction._install_bytes_noclobber

        def fail_first_mutation(path, content, safety_root, error):
            if os.path.normcase(path) == os.path.normcase(first_path):
                raise OSError("injected first-operation failure")
            return real_install(path, content, safety_root, error)

        with mock.patch.object(transaction, "_install_bytes_noclobber", side_effect=fail_first_mutation):
            with self.assertRaisesRegex(OSError, "injected first-operation failure"):
                transaction.apply_manifest(self.vault, manifest, backup)
        self._write("second.md", "second\n")

        with self.assertRaisesRegex(ValueError, "ambiguous_partial_state:20-second"):
            transaction.rollback_manifest(self.vault, backup)

        self.assertFalse(os.path.exists(first_path))
        self.assertEqual(self._read("second.md"), "second\n")

    @unittest.skipUnless(os.name == "nt", "junctions are a Windows reparse-point fixture")
    def test_rollback_rejects_a_swapped_backup_files_junction_when_platform_permits(self):
        manifest = transaction.build_manifest(
            self.vault, [self._operations()[1]], 1, "shared_known", 1.0
        )
        backup = self._backup("junction-backup")
        transaction.apply_manifest(self.vault, manifest, backup)
        original_files = os.path.join(backup, "files")
        retained_files = os.path.join(backup, "files-original")
        outside_files = os.path.join(self.base, "outside-backup-files")
        os.rename(original_files, retained_files)
        shutil.copytree(retained_files, outside_files)
        created = subprocess.run(
            ["cmd", "/c", "mklink", "/J", original_files, outside_files],
            capture_output=True,
            text=True,
        )
        if created.returncode != 0:
            os.rename(retained_files, original_files)
            self.skipTest("junctions unavailable: " + created.stderr.strip())
        try:
            with self.assertRaisesRegex(ValueError, "reparse_point"):
                transaction.rollback_manifest(self.vault, backup)
            self.assertEqual(self._read("nested/notes/edit.md"), "after edit\n")
        finally:
            os.rmdir(original_files)

    def test_backup_must_be_a_new_sibling_directory(self):
        manifest = transaction.build_manifest(
            self.vault, [self._operations()[1]], 1, "shared_known", 0.91
        )
        nested_backup = os.path.join(self.vault, "backup")
        with self.assertRaisesRegex(ValueError, "backup_not_sibling"):
            transaction.apply_manifest(self.vault, manifest, nested_backup)
        existing = self._backup("existing")
        os.mkdir(existing)
        with self.assertRaisesRegex(ValueError, "backup_already_exists"):
            transaction.apply_manifest(self.vault, manifest, existing)


if __name__ == "__main__":
    unittest.main()
