import hashlib
import json
import os
import sys
import tempfile
import unittest
from copy import deepcopy

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
sys.path.insert(0, os.path.join(ROOT, "hooks", "lib"))

import policy


def remove_path(mapping, path):
    """Remove one declared policy path from a deep-copied policy."""
    target = mapping
    for key in path[:-1]:
        target = target[key]
    del target[path[-1]]


class PolicyTest(unittest.TestCase):
    def setUp(self):
        self.policy_path = os.path.join(ROOT, "docs", "vault-policy.yaml")
        self.fixture_path = os.path.join(ROOT, "tests", "fixtures", "policy_cases.json")
        self.contract = policy.load_policy(self.policy_path)

    def test_golden_fixture_has_exactly_thirty_named_cases_in_four_quadrants(self):
        """Catches a missing or misclassified governance regression case."""
        with open(self.fixture_path, encoding="utf-8") as handle:
            cases = json.load(handle)
        self.assertEqual(len(cases), 30)
        self.assertEqual(
            {case["name"] for case in cases},
            {
                "valid_project", "valid_area", "valid_resource", "valid_docs_exception",
                "valid_moc_exception", "valid_template_exception", "valid_archive_plan",
                "valid_inbox_capture", "missing_okm", "invalid_enum", "title_over_limit",
                "tags_below_min", "tags_above_max", "invalid_date", "dated_without_valid_until",
                "pointer_without_wikilink", "operational_outside_exception", "malformed_frontmatter",
                "unknown_owner", "confidence_below_threshold", "project_in_area_path",
                "plan_outside_allowed", "path_traversal", "archive_outside_archive_root",
                "orphan_link", "stale_dated_note", "supersedes_missing_target", "conflict_pair",
                "duplicate_canonical_title", "invalid_backlink_target",
            },
        )
        counts = {}
        for case in cases:
            self.assertEqual(set(case), {"name", "relative_path", "content", "expected_status", "expected_errors", "quadrant"})
            self.assertTrue(case["name"])
            counts[case["quadrant"]] = counts.get(case["quadrant"], 0) + 1
        self.assertEqual(counts, {"valid": 8, "schema": 10, "routing": 6, "lifecycle": 6})
        inbox = next(case for case in cases if case["name"] == "valid_inbox_capture")
        for field in ("okm", "title", "created", "tags", "status", "kind"):
            self.assertIn(field + ":", inbox["content"])

    def test_load_policy_preserves_required_contract(self):
        """Catches a loader that silently omits a required policy section."""
        loaded = self.contract
        self.assertEqual(loaded["policy_version"], 1)
        self.assertEqual(loaded["source_documents"], ["docs/FILE-ROUTING-GUIDE.md", "docs/FILE-CONTENT-SPEC.md"])
        self.assertEqual(loaded["frontmatter"]["required"], ["okm", "title", "created", "tags", "status", "kind"])
        self.assertEqual(loaded["frontmatter"]["okm"], ["timeless", "dated", "pointer"])
        self.assertEqual(loaded["routing"]["confidence_threshold"], 0.7)

    def test_policy_digest_is_deterministic(self):
        """Catches nondeterministic policy identity used by downstream governance checks."""
        loaded = self.contract
        self.assertEqual(policy.policy_digest(loaded), policy.policy_digest(loaded))

    def test_non_strict_validation_warns_for_unknown_top_level_key(self):
        """Catches hooks rejecting a forward-compatible policy extension."""
        loaded = deepcopy(self.contract)
        loaded["future_extension"] = {"enabled": True}
        errors, warnings = policy.validate_policy_report(loaded, strict=False)
        self.assertEqual(errors, [])
        self.assertEqual(warnings, ["unknown_top_level_key:future_extension"])

    def test_warning_preserving_loader_surfaces_unknown_key(self):
        """Catches normal hook callers losing a forward-compatible policy warning."""
        with open(self.policy_path, encoding="utf-8") as handle:
            future_policy = json.load(handle)
        future_policy["future_extension"] = {"enabled": True}
        with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", encoding="utf-8", delete=False) as handle:
            json.dump(future_policy, handle)
            future_path = handle.name
        try:
            loaded, warnings = policy.load_policy_with_warnings(future_path)
        finally:
            os.unlink(future_path)
        self.assertEqual(loaded["future_extension"], {"enabled": True})
        self.assertEqual(warnings, ["unknown_top_level_key:future_extension"])

    def test_strict_validation_rejects_unknown_top_level_key(self):
        """Catches strict tooling accepting an unrecognized policy contract section."""
        loaded = deepcopy(self.contract)
        loaded["future_extension"] = {"enabled": True}
        self.assertEqual(policy.validate_policy(loaded), ["unknown_top_level_key:future_extension"])

    def test_validation_rejects_missing_policy_sections_and_required_anchors(self):
        """Catches a partially specified policy being accepted as an executable contract."""
        loaded = self.contract
        for path in policy.REQUIRED_POLICY_PATHS:
            candidate = deepcopy(loaded)
            remove_path(candidate, path)
            errors = policy.validate_policy(candidate)
            self.assertIn("missing_policy_key:" + ".".join(path), errors)

    def test_loader_uses_environment_policy_path_and_returns_an_independent_copy(self):
        """Catches hooks ignoring an isolated policy path or sharing mutable policy state."""
        with tempfile.TemporaryDirectory() as directory:
            configured_path = os.path.join(directory, "policy.yaml")
            with open(self.policy_path, encoding="utf-8") as source:
                fixture = json.load(source)
            with open(configured_path, "w", encoding="utf-8") as target:
                json.dump(fixture, target)
            previous = os.environ.get("OBSIDIAN_POLICY_PATH")
            os.environ["OBSIDIAN_POLICY_PATH"] = configured_path
            try:
                loaded = policy.load_policy(directory)
                loaded["frontmatter"]["required"].append("test_only")
                reloaded = policy.load_policy(directory)
            finally:
                if previous is None:
                    os.environ.pop("OBSIDIAN_POLICY_PATH", None)
                else:
                    os.environ["OBSIDIAN_POLICY_PATH"] = previous
        self.assertNotIn("test_only", reloaded["frontmatter"]["required"])

    def test_loader_reports_missing_and_malformed_policy_paths(self):
        """Catches opaque loader errors that leave hook users without a policy path."""
        with tempfile.TemporaryDirectory() as directory:
            missing_path = os.path.join(directory, "missing-policy.yaml")
            with self.assertRaisesRegex(ValueError, "policy_path_not_found:.*missing-policy.yaml"):
                policy.load_policy(missing_path)
            malformed_path = os.path.join(directory, "malformed-policy.yaml")
            with open(malformed_path, "w", encoding="utf-8") as handle:
                handle.write("{ not-json")
            with self.assertRaisesRegex(ValueError, "malformed_policy:.*malformed-policy.yaml"):
                policy.load_policy(malformed_path)
            non_utf8_path = os.path.join(directory, "non-utf8-policy.yaml")
            with open(non_utf8_path, "wb") as handle:
                handle.write(b"\xff")
            with self.assertRaisesRegex(ValueError, "malformed_policy:.*non-utf8-policy.yaml"):
                policy.load_policy(non_utf8_path)

    def test_validation_reports_wrong_types_with_policy_paths(self):
        """Catches a policy shape error being reported as an unactionable generic failure."""
        candidate = deepcopy(self.contract)
        candidate["frontmatter"]["required"] = "okm"
        candidate["routing"]["confidence_threshold"] = "0.7"
        errors = policy.validate_policy(candidate)
        self.assertIn("invalid_policy_type:frontmatter.required:expected_list", errors)
        self.assertIn("invalid_policy_type:routing.confidence_threshold:expected_number", errors)

    def test_validation_reports_duplicate_capabilities_with_policy_path(self):
        """Catches a capability grant being repeated in a policy section."""
        candidate = deepcopy(self.contract)
        candidate["capabilities"]["writing"] = ["create_inbox", "create_inbox"]
        errors = policy.validate_policy(candidate)
        self.assertEqual(errors, ["duplicate_capability:capabilities.writing:create_inbox"])

    def test_policy_rules_have_unique_precedence_and_ids(self):
        """Catches ambiguous routing metadata before downstream tools consume it."""
        errors = policy.validate_policy(self.contract, strict=True)
        self.assertEqual(errors, [])
        self.assertEqual(
            len(self.contract["routing"]["rules"]),
            len({rule["id"] for rule in self.contract["routing"]["rules"]}),
        )
        self.assertEqual(
            len(self.contract["routing"]["rules"]),
            len({rule["precedence"] for rule in self.contract["routing"]["rules"]}),
        )

    def test_validation_rejects_duplicate_rule_ids_and_same_precedence_conflicts(self):
        """Catches ambiguous routing rules that would route identical notes differently."""
        candidate = deepcopy(self.contract)
        candidate["routing"]["rules"].append(deepcopy(candidate["routing"]["rules"][0]))
        candidate["routing"]["rules"][-1]["precedence"] = candidate["routing"]["rules"][0]["precedence"] + 1
        errors = policy.validate_policy(candidate)
        self.assertIn("duplicate_routing_rule_id:routing.rules.project-owner", errors)

        candidate = deepcopy(self.contract)
        candidate["routing"]["rules"].append(deepcopy(candidate["routing"]["rules"][0]))
        candidate["routing"]["rules"][-1]["id"] = "project-owner-shadow"
        errors = policy.validate_policy(candidate)
        self.assertIn("duplicate_routing_rule_precedence:routing.rules.100", errors)

    def test_validation_rejects_invalid_rule_fields_and_boolean_precedence(self):
        """Catches malformed routing rules and bool/int confusion in strict validation."""
        candidate = deepcopy(self.contract)
        candidate["routing"]["rules"][0]["id"] = "bad id"
        candidate["routing"]["rules"][0]["precedence"] = True
        candidate["routing"]["rules"][0]["selector"] = "../outside"
        candidate["routing"]["rules"][0]["target"] = "../outside/{slug}"
        errors = policy.validate_policy(candidate)
        self.assertIn("invalid_routing_rule_id:routing.rules[0]:bad id", errors)
        self.assertIn("invalid_policy_type:routing.rules[0].precedence:expected_integer", errors)
        self.assertIn("invalid_routing_rule_selector:routing.rules[0]:../outside", errors)
        self.assertIn("invalid_routing_rule_target:routing.rules[0]:../outside/{slug}", errors)

    def test_validation_rejects_reverse_placeholder_mismatch_malformed_braces_and_unknown_names(self):
        """Catches target-only placeholders and malformed brace syntax in routing templates."""
        candidate = deepcopy(self.contract)
        candidate["routing"]["rules"][4]["target"] = "docs/{area}/{slug}.md"
        errors = policy.validate_policy(candidate)
        self.assertIn("routing_rule_placeholder_mismatch:routing.rules[4]", errors)

        malformed_cases = [
            ("selector", "20-Areas/{}/", "invalid_routing_rule_selector:routing.rules[1]:20-Areas/{}/"),
            ("selector", "20-Areas/{name/", "invalid_routing_rule_selector:routing.rules[1]:20-Areas/{name/"),
            ("target", "20-Areas/{area}/{name", "invalid_routing_rule_target:routing.rules[1]:20-Areas/{area}/{name"),
            ("target", "00-Inbox/pending_review/{}/x.md", "invalid_routing_rule_target:routing.rules[1]:00-Inbox/pending_review/{}/x.md"),
            ("target", "20-Areas/{area}/{name}.md", "invalid_routing_rule_target:routing.rules[1]:20-Areas/{area}/{name}.md"),
            ("target", "20-Areas/{area}/{unbound}/{slug}.md", "invalid_routing_rule_target:routing.rules[1]:20-Areas/{area}/{unbound}/{slug}.md"),
        ]
        for field, value, expected in malformed_cases:
            with self.subTest(field=field, value=value):
                candidate = deepcopy(self.contract)
                candidate["routing"]["rules"][1][field] = value
                errors = policy.validate_policy(candidate)
                self.assertIn(expected, errors)

    def test_validation_rejects_unknown_routing_keys_without_affecting_top_level_extension_warnings(self):
        """Catches silent acceptance of unsupported nested routing keys."""
        candidate = deepcopy(self.contract)
        candidate["routing"]["future"] = {"enabled": True}
        errors, warnings = policy.validate_policy_report(candidate, strict=False)
        self.assertIn("unknown_routing_key:routing.future", errors)
        self.assertEqual(warnings, [])

        candidate["future_extension"] = {"enabled": True}
        errors, warnings = policy.validate_policy_report(candidate, strict=False)
        self.assertIn("unknown_routing_key:routing.future", errors)
        self.assertEqual(warnings, ["unknown_top_level_key:future_extension"])

    def test_validation_rejects_non_string_empty_absolute_and_traversal_source_documents(self):
        """Catches invalid source document members before sync checks coerce them."""
        candidate = deepcopy(self.contract)
        candidate["source_documents"] = [7, "", "/tmp/outside.md", "docs/../secret.md"]
        errors = policy.validate_policy(candidate)
        self.assertIn("invalid_source_document_type:source_documents[0]:expected_string", errors)
        self.assertIn("invalid_source_document_path:source_documents[1]:", errors)
        self.assertIn("invalid_source_document_path:source_documents[2]:/tmp/outside.md", errors)
        self.assertIn("invalid_source_document_path:source_documents[3]:docs/../secret.md", errors)

    def test_policy_status_reports_source_drift_without_mutating_the_vault(self):
        """Catches read-only drift auditing silently rewriting source documents."""
        with tempfile.TemporaryDirectory() as vault_root:
            docs_dir = os.path.join(vault_root, "docs")
            os.makedirs(docs_dir)
            content_spec = os.path.join(docs_dir, "FILE-CONTENT-SPEC.md")
            routing_guide = os.path.join(docs_dir, "FILE-ROUTING-GUIDE.md")
            exact_metadata = "<!-- governance-metadata policy_version: 1 -->\n"
            with open(routing_guide, "w", encoding="utf-8") as handle:
                handle.write(exact_metadata + "# Routing\n")
            with open(content_spec, "w", encoding="utf-8") as handle:
                handle.write("# Content\n")

            with open(content_spec, encoding="utf-8") as handle:
                original = handle.read()
            status = policy.policy_status(vault_root, self.contract, require_source_sync=False)
            with open(content_spec, encoding="utf-8") as handle:
                current = handle.read()

        self.assertEqual(current, original)
        self.assertFalse(status["ok"])
        self.assertEqual(status["policy_version"], 1)
        self.assertEqual(status["policy_digest"], policy.policy_digest(self.contract))
        self.assertEqual(
            status["errors"],
            ["source_policy_version_drift:docs/FILE-CONTENT-SPEC.md:expected_1"],
        )
        self.assertEqual(status["warnings"], [])
        self.assertTrue(status["read_only"])

    def test_policy_status_can_fail_closed_for_formal_source_sync_callers(self):
        """Catches write callers proceeding after source-policy drift was detected."""
        with tempfile.TemporaryDirectory() as vault_root:
            docs_dir = os.path.join(vault_root, "docs")
            os.makedirs(docs_dir)
            exact_metadata = "<!-- governance-metadata policy_version: 1 -->\n"
            with open(os.path.join(docs_dir, "FILE-ROUTING-GUIDE.md"), "w", encoding="utf-8") as handle:
                handle.write(exact_metadata)
            with open(os.path.join(docs_dir, "FILE-CONTENT-SPEC.md"), "w", encoding="utf-8") as handle:
                handle.write("# Missing metadata\n")

            with self.assertRaisesRegex(
                ValueError,
                r"^policy_source_sync_failed:source_policy_version_drift:docs/FILE-CONTENT-SPEC\.md:expected_1$",
            ):
                policy.policy_status(vault_root, self.contract, require_source_sync=True)

    def test_policy_status_reports_ok_with_exact_metadata_and_stable_digest(self):
        """Catches equivalent policies producing different status digests or false drift."""
        with tempfile.TemporaryDirectory() as vault_root:
            docs_dir = os.path.join(vault_root, "docs")
            os.makedirs(docs_dir)
            exact_metadata = "<!-- governance-metadata policy_version: 1 -->\n"
            for name in ("FILE-ROUTING-GUIDE.md", "FILE-CONTENT-SPEC.md"):
                with open(os.path.join(docs_dir, name), "w", encoding="utf-8") as handle:
                    handle.write(exact_metadata + "# Synced\n")

            reordered = {
                "capabilities": deepcopy(self.contract["capabilities"]),
                "exceptions": deepcopy(self.contract["exceptions"]),
                "freshness": deepcopy(self.contract["freshness"]),
                "frontmatter": deepcopy(self.contract["frontmatter"]),
                "policy_version": self.contract["policy_version"],
                "routing": deepcopy(self.contract["routing"]),
                "source_documents": list(reversed(self.contract["source_documents"])),
                "supersession": deepcopy(self.contract["supersession"]),
            }
            status = policy.policy_status(vault_root, reordered, require_source_sync=False)

        self.assertEqual(
            status,
            {
                "ok": True,
                "policy_version": 1,
                "policy_digest": policy.policy_digest(self.contract),
                "errors": [],
                "warnings": [],
                "read_only": True,
            },
        )

    def test_policy_digest_canonicalizes_object_keys_arrays_and_boolean_values(self):
        """Catches semantically equivalent policy projections producing different identities."""
        first = {"enabled": True, "capabilities": ["write", "read"], "nested": {"x": False}}
        second = {"nested": {"x": False}, "capabilities": ["read", "write"], "enabled": True}
        self.assertEqual(policy.policy_digest(first), policy.policy_digest(second))

    def test_source_sync_reports_missing_documents_and_policy_version_drift(self):
        """Catches source-document drift without requiring a hook exception."""
        with tempfile.TemporaryDirectory() as vault_root:
            docs_dir = os.path.join(vault_root, "docs")
            os.makedirs(docs_dir)
            guide = os.path.join(docs_dir, "guide.md")
            with open(guide, "w", encoding="utf-8") as handle:
                handle.write("<!-- governance-metadata\npolicy_version: 1\n-->\n")
            candidate = {"policy_version": 1, "source_documents": ["docs/missing.md", "docs/guide.md"]}
            self.assertEqual(
                policy.check_source_sync(vault_root, candidate),
                ["missing_source_document:docs/missing.md"],
            )
            with open(guide, "w", encoding="utf-8") as handle:
                handle.write("<!-- governance-metadata\npolicy_version: 2\n-->\n")
            self.assertEqual(
                policy.check_source_sync(vault_root, candidate),
                ["missing_source_document:docs/missing.md", "source_policy_version_drift:docs/guide.md:expected_1"],
            )

    def test_source_sync_rejects_absolute_and_traversal_paths_without_reading_them(self):
        """Catches a policy path escaping the vault before source content is opened."""
        with tempfile.TemporaryDirectory() as vault_root, tempfile.TemporaryDirectory() as outside_root:
            outside_file = os.path.join(outside_root, "secret.md")
            with open(outside_file, "w", encoding="utf-8") as handle:
                handle.write("<!-- governance-metadata\npolicy_version: 1\n-->")
            traversal = "../" + os.path.basename(outside_root) + "/secret.md"
            candidate = {"policy_version": 1, "source_documents": [outside_file, traversal]}
            self.assertEqual(
                policy.check_source_sync(vault_root, candidate),
                [
                    "invalid_source_document_path:source_documents[0]:" + outside_file.replace("\\", "/"),
                    "invalid_source_document_path:source_documents[1]:" + traversal,
                ],
            )

    def test_source_sync_rejects_in_vault_traversal_segments_before_reading(self):
        """Catches normalized paths concealing a forbidden traversal segment."""
        with tempfile.TemporaryDirectory() as vault_root:
            docs_dir = os.path.join(vault_root, "docs")
            os.makedirs(docs_dir)
            with open(os.path.join(docs_dir, "guide.md"), "w", encoding="utf-8") as handle:
                handle.write("<!-- governance-metadata\npolicy_version: 1\n-->")
            candidate = {"policy_version": 1, "source_documents": ["docs/../docs/guide.md"]}
            self.assertEqual(
                policy.check_source_sync(vault_root, candidate),
                ["invalid_source_document_path:source_documents[0]:docs/../docs/guide.md"],
            )


if __name__ == "__main__":
    unittest.main()
