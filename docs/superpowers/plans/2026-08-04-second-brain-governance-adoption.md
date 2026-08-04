# Second-Brain Governance Adoption Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Upgrade the existing `obsidian-suite` governance kernel so every canonical note has a deterministic owner and content decision, while recall and maintenance remain useful, explainable, read-bounded, and reversible.

**Architecture:** Preserve the current pure Python policy, validator, router, recall, freshness, linker, MOC, capability, and manifest modules. Add a shared quadrant/context contract and a unified governance decision layer, then expose a read-only review queue and evidence-rich maintenance digest through the existing hooks and skills. Formal Vault mutations continue to require an accepted manifest, a capability scoped to the exact target, verification, and authorized rollback.

**Tech Stack:** Python 3 standard library, `unittest`, JSON-compatible YAML, Markdown, existing Codex hook protocol, existing `obsidian-suite` state and manifest files. No new runtime dependency.

## Global Constraints

- Human-readable `FILE-ROUTING-GUIDE.md` and `FILE-CONTENT-SPEC.md` remain the Vault governance source of truth.
- `docs/vault-policy.yaml` remains the versioned machine-readable execution projection and must carry a deterministic SHA-256 policy digest.
- Formal writes fail closed on invalid policy, source-policy drift, path traversal, reparse points, schema hard errors, route conflicts, missing capability, or manifest drift.
- Capture may degrade into `00-Inbox/unprocessed`, but the event must record `degraded=true` and the note must not become canonical automatically.
- Routing, linking, MOC, freshness, supersession, archive, and duplicate handling are advisory until the user accepts an exact manifest.
- No implicit delete, merge, archive, reorder, move, or Vault rewrite is introduced.
- Four-quadrant context remains event and manifest metadata, not note frontmatter, a note type, or a PARA directory.
- Recall starts from INDEX/MOC discovery, returns canonical/related/freshness/conflicts/gaps, reads no more than 8 evidence notes, and proposes no more than 5 link changes.
- The first real-Vault execution remains read-only; no test or audit may write, move, archive, delete, or rewrite the configured Vault.
- All test subprocesses use UTF-8 explicitly on Windows: `$env:PYTHONIOENCODING='utf-8'` and `subprocess.run(..., encoding='utf-8')`.
- No commit or push is performed during plan writing or implementation until the user explicitly authorizes the Git operation.

---

## Current File Map and Ownership

| File | Responsibility after this plan |
|---|---|
| `hooks/lib/policy.py` | Load, validate, digest, source-sync status, and policy projection checks. |
| `hooks/lib/context.py` | Canonical four-quadrant labels, legacy-label normalization, and classification. |
| `hooks/lib/governance.py` | Compose validation, route, freshness, authority, duplicate, and quadrant results into one decision. |
| `hooks/lib/validator.py` | Pure frontmatter, body, path, cross-field, and structural validation. |
| `hooks/lib/router.py` | Pure deterministic route resolution; no filesystem mutation. |
| `hooks/lib/recall.py` | Vault snapshot, bounded recall, evidence packet, freshness/conflict/gap sections. |
| `hooks/lib/recall_ranker.py` | Deterministic score breakdown and canonical-first tie-breaking. |
| `hooks/lib/maintenance.py` | Read-only review queue and prioritized maintenance digest. |
| `hooks/lib/freshness.py` | Existing dated-note, supersession, conflict, and freshness scanning. |
| `hooks/lib/linker.py` and `hooks/lib/moc.py` | Existing advisory link/MOC plan generation, consuming the unified governance contract. |
| `hooks/lib/state.py` and `hooks/lib/transaction.py` | Existing capability, event, manifest, backup, verify, and rollback boundaries. |
| `hooks/pre-write-guard.py` | Enforce the unified decision before Write/Edit/MultiEdit. |
| `hooks/prompt-intent.py` | Attach normalized capture/recall intent and quadrant metadata. |
| `hooks/post-write-processor.py` | Record one consistent post-write governance observation and target maintenance facts. |
| `hooks/stop-report.py` | Emit a read-only session summary and a bounded actionable maintenance queue. |
| `skills/writing/SKILL.md` | Fast Capture behavior and canonicalization boundary. |
| `skills/lifecycle/SKILL.md` | Review queue, route proposal, manifest acceptance, and lifecycle maintenance. |
| `skills/link/SKILL.md` | Advisory link/MOC proposals and explicit acceptance boundary. |
| `skills/recall/SKILL.md` | Evidence packet contract and read budget. |
| `README.md` | Operational contract, safety invariants, metrics, and read-only audit commands. |

## Shared Contracts Used by Later Tasks

### Quadrant contract

`hooks/lib/context.py` exposes:

```python
QUADRANTS = ("共同已知", "我的未知", "你的未知", "共同未知")

def normalize_quadrant(value: str | None) -> str:
    """Return one canonical quadrant label or raise ValueError."""

def classify_quadrant(context: dict, missing_context: list[str]) -> str:
    """Classify a prompt without writing to the Vault."""
```

Legacy values `未知未知` and `你的已知、我的未知` are accepted only at the adapter boundary and normalized to `共同未知` and `我的未知` respectively.

### Unified governance decision

`hooks/lib/governance.py` exposes:

```python
def evaluate_note(
    path: str,
    content: str,
    policy: dict,
    existing_notes: list[dict] | None = None,
    context: dict | None = None,
) -> dict:
    """Return a pure, explainable accept/review/repair/block decision."""
```

The stable result shape is:

```python
{
    "decision": "accept",
    "route": {
        "status": "route",
        "target": "10-Projects/alpha",
        "owner": "alpha",
        "confidence": 0.93,
        "rule_id": "project-owner",
        "matched_rules": ["project-owner"],
        "reasons": ["project path", "owner matches path"],
        "quadrant": "共同已知",
    },
    "validation": {
        "hard_errors": [],
        "warnings": [],
        "exempt": False,
    },
    "freshness": {
        "status": "current",
        "reasons": [],
    },
    "authority": {
        "status": "canonical_candidate",
        "owner": "alpha",
        "policy_version": 1,
        "policy_digest": "64-lowercase-hex-characters",
    },
    "duplicate_candidates": [],
    "quadrant": "共同已知",
}
```

`decision` is `accept` only when the route is unique, structural validation has no hard errors, and the note is eligible for canonical status. `review` is used for low confidence, route ambiguity, duplicate candidates, or lifecycle conflicts. `repair` is used for correctable content errors. `block` is used for policy, path, schema, or route-boundary failures. Source synchronization is checked by the hook adapter before this pure function and is recorded in the same decision event; `evaluate_note` never reads Vault files.

### Maintenance item contract

`hooks/lib/maintenance.py` exposes:

```python
def build_maintenance_digest(
    vault_root: str,
    today: str,
    limit: int = 10,
) -> dict:
    """Return a deterministic, read-only prioritized maintenance digest."""
```

Each item contains `item_id`, `kind`, `priority`, `target`, `reason`, `evidence`, `recommended_action`, `requires_confirmation`, and `snapshot_digest`. The digest contains `items`, `counts`, `policy_status`, `snapshot_digest`, and `read_only=True`.

## Test Fixture Contract

Task 1 extends `tests/helpers.py` with this deterministic note factory so later test snippets do not depend on hidden fixtures:

```python
def governed_note(**overrides) -> str:
    fields = {
        "okm": "timeless",
        "title": "Example Note",
        "created": "2026-08-04",
        "tags": "[one, two, three]",
        "status": "active",
        "kind": "knowledge",
    }
    fields.update(overrides)
    frontmatter = "\n".join(f"{key}: {value}" for key, value in fields.items())
    return "---\n" + frontmatter + "\n---\n# Example\n"
```

New unit test classes that use `self.contract` and `self.vault_root` define them in `setUp` with `policy.load_policy("")` and a temporary Vault fixture. The test helper never points a unit test at the real configured Vault.

---

### Task 1: Freeze shared context semantics and make Windows test evidence deterministic

**Files:**
- Create: `hooks/lib/context.py`
- Create: `tests/unit/test_context.py`
- Modify: `tests/helpers.py:run_hook`
- Modify: `tests/hook/test_recall_hooks.py`
- Modify: `tests/hook/test_post_stop.py`

**Interfaces:**
- Consumes: existing prompt `context`, `missing_context`, and legacy quadrant strings.
- Produces: `QUADRANTS`, `normalize_quadrant`, `classify_quadrant`, `governed_note`, and UTF-8-safe hook test execution for Tasks 2–7.

- [ ] **Step 1: Write the failing context tests**

```python
def test_normalize_quadrant_rejects_unknown_values():
    with self.assertRaises(ValueError):
        context.normalize_quadrant("自由发挥")

def test_classify_quadrant_requires_no_question_when_context_is_complete(self):
    value = context.classify_quadrant(
        {"target": "alpha", "background": "known", "deliverable": "answer", "boundary": "read-only"},
        [],
    )
    self.assertEqual(value, "共同已知")

def test_legacy_labels_are_normalized(self):
    self.assertEqual(context.normalize_quadrant("未知未知"), "共同未知")
    self.assertEqual(context.normalize_quadrant("你的已知、我的未知"), "我的未知")
```

- [ ] **Step 2: Run the focused test and verify it fails**

Run: `py -3 -X utf8 -m unittest tests.unit.test_context -v`

Expected: `ImportError: No module named 'context'`.

- [ ] **Step 3: Implement the canonical quadrant mapping**

Implement `context.py` with the exact four labels, the two legacy aliases above, explicit validation, and this classification order: explicit valid `context["quadrant"]`, complete target/background/deliverable/boundary, missing user-owned context, explicit experiment/hypothesis, then `共同未知`.

- [ ] **Step 4: Make hook subprocess tests explicitly UTF-8**

Change `tests/helpers.py:run_hook` to call:

```python
r = subprocess.run(
    [sys.executable, script],
    input=json.dumps(payload, ensure_ascii=False),
    capture_output=True,
    text=True,
    encoding="utf-8",
    errors="replace",
    env={**env, "PYTHONIOENCODING": "utf-8"},
)
```

Keep the production hook protocol unchanged; this change makes Windows test evidence reproducible rather than hiding a code-page failure.

- [ ] **Step 5: Run context and hook regression tests**

Run: `$env:PYTHONIOENCODING='utf-8'; py -3 -X utf8 -m unittest tests.unit.test_context tests.hook.test_recall_hooks tests.hook.test_post_stop -v`

Expected: PASS, with no `None` stdout/stderr caused by child-process decode errors.

- [ ] **Step 6: Commit the isolated contract change**

```text
git add hooks/lib/context.py tests/unit/test_context.py tests/helpers.py tests/hook/test_recall_hooks.py tests/hook/test_post_stop.py
git commit -m "test: stabilize quadrant and hook encoding contracts"
```

Do not run this commit command until the user authorizes Git operations.

### Task 2: Make policy projection and source synchronization enforceable

**Files:**
- Modify: `docs/vault-policy.yaml`
- Modify: `hooks/lib/policy.py`
- Modify: `tests/unit/test_policy.py`
- Modify: `tests/test_policy_sync.py`
- Modify: `tests/fixtures/policy_cases.json`

**Interfaces:**
- Consumes: existing policy projection and Vault source documents.
- Produces: `policy_status(vault_root, policy, require_source_sync=False) -> dict` and deterministic routing-rule metadata consumed by Tasks 3 and 7.

- [ ] **Step 1: Add failing tests for policy status and precedence**

```python
def test_policy_status_reports_source_drift_without_mutating_the_vault(self):
    status = policy.policy_status(self.vault_root, self.contract, require_source_sync=False)
    self.assertFalse(status["ok"])
    self.assertIn("source_policy_version_drift", " ".join(status["errors"]))
    self.assertTrue(status["read_only"])

def test_policy_rules_have_unique_precedence_and_ids(self):
    errors = policy.validate_policy(self.contract, strict=True)
    self.assertEqual(errors, [])
    self.assertEqual(
        len(self.contract["routing"]["rules"]),
        len({rule["id"] for rule in self.contract["routing"]["rules"]}),
    )
```

- [ ] **Step 2: Run policy tests and verify the new assertions fail**

Run: `$env:PYTHONIOENCODING='utf-8'; py -3 -X utf8 -m unittest tests.unit.test_policy tests.test_policy_sync -v`

Expected: failure because `policy_status` and `routing.rules` do not exist.

- [ ] **Step 3: Extend the policy projection with explicit routing rules**

Add deterministic rules with unique IDs and precedence values, including `project-owner`, `area-root`, `resource-root`, `pending-review`, and explicit exception paths. Keep the existing root, enum, freshness, supersession, and capability values unchanged. Add type validation for `routing.rules`, each rule ID, precedence, path selector, and target template.

- [ ] **Step 4: Implement `policy_status` and strict source-sync behavior**

Return exactly:

```python
{
    "ok": False,
    "policy_version": 1,
    "policy_digest": "64-lowercase-hex-characters",
    "errors": ["source_policy_version_drift:docs/FILE-CONTENT-SPEC.md:expected_1"],
    "warnings": [],
    "read_only": True,
}
```

`require_source_sync=True` raises a stable `ValueError` for formal write callers; `False` returns the report for read-only audits and stop summaries. Do not modify external source documents from the plugin.

- [ ] **Step 5: Add source metadata fixtures and rerun policy tests**

Use a temporary Vault fixture containing both source documents and this exact metadata block:

```markdown
<!-- governance-metadata policy_version: 1 -->
```

Assert matching documents return `ok=True`, missing metadata returns the deterministic drift code, and policy digest remains stable under equivalent JSON key order.

- [ ] **Step 6: Commit the policy contract change**

```text
git add docs/vault-policy.yaml hooks/lib/policy.py tests/unit/test_policy.py tests/test_policy_sync.py tests/fixtures/policy_cases.json
git commit -m "feat: enforce policy projection and source synchronization"
```

### Task 3: Centralize route, content, lifecycle, and authority decisions

**Files:**
- Create: `hooks/lib/governance.py`
- Modify: `hooks/lib/router.py`
- Modify: `hooks/lib/validator.py`
- Modify: `hooks/pre-write-guard.py`
- Modify: `hooks/post-write-processor.py`
- Create: `tests/unit/test_governance.py`
- Modify: `tests/unit/test_router.py`
- Modify: `tests/unit/test_validator.py`
- Modify: `tests/hook/test_governance_flow.py`

**Interfaces:**
- Consumes: `policy_status`, `context.normalize_quadrant`, existing `validator.validate_note`, existing `router.route_note`, and optional `existing_notes` metadata.
- Produces: `evaluate_note` and a route result with `rule_id` and `matched_rules`; hook callers stop composing separate, contradictory decisions.

- [ ] **Step 1: Add failing tests for unified decisions**

```python
def test_evaluate_note_accepts_a_unique_canonical_project(self):
    result = governance.evaluate_note(
        "10-Projects/alpha/decision.md",
        governed_note(owner="alpha", kind="decision"),
        self.contract,
    )
    self.assertEqual(result["decision"], "accept")
    self.assertEqual(result["authority"]["status"], "canonical_candidate")
    self.assertEqual(result["route"]["rule_id"], "project-owner")

def test_evaluate_note_routes_low_confidence_capture_to_review(self):
    result = governance.evaluate_note(
        "00-Inbox/candidate.md",
        governed_note(confidence="0.50"),
        self.contract,
    )
    self.assertEqual(result["decision"], "review")
    self.assertEqual(result["route"]["target"], "00-Inbox/pending_review")

def test_evaluate_note_blocks_two_matching_route_rules(self):
    contract = copy.deepcopy(self.contract)
    contract["routing"]["rules"].append({
        "id": "duplicate-project-owner",
        "precedence": 30,
        "path_prefix": "10-Projects/",
        "target_template": "10-Projects/{owner}",
    })
    result = governance.evaluate_note(
        "10-Projects/alpha/decision.md",
        governed_note(owner="alpha"),
        contract,
    )
    self.assertEqual(result["decision"], "block")
    self.assertIn("route_rule_conflict", result["validation"]["hard_errors"])
```

- [ ] **Step 2: Run governance tests and verify the missing module failure**

Run: `py -3 -X utf8 -m unittest tests.unit.test_governance -v`

Expected: `ImportError: No module named 'governance'`.

- [ ] **Step 3: Implement deterministic route resolution**

Update `route_note` to evaluate every matching policy rule, sort by explicit precedence, reject ties, derive a project owner from `frontmatter.owner` or the project path segment, and return the existing keys plus `rule_id` and `matched_rules`. Preserve `status`, `target`, `owner`, `confidence`, `reasons`, and canonical quadrant labels for existing callers.

- [ ] **Step 4: Separate structural errors from lifecycle advisories**

Keep missing fields, malformed frontmatter, invalid enums, unsafe paths, invalid cross-field values, and policy conflicts in `hard_errors`. Return stale, possible duplicate, missing related links, unresolved conflict evidence, and MOC opportunities in a separate advisory/lifecycle result consumed by `governance.evaluate_note`. A stale existing note must remain readable and recallable; it must not be silently refreshed.

- [ ] **Step 5: Implement `evaluate_note` and duplicate candidate detection**

Use `existing_notes` as a list of dictionaries with `path`, `title`, `owner`, `kind`, `status`, and `content_sha256`. Match duplicate candidates only when owner, normalized title, and kind agree; never use a hard-coded title sentinel. Return `review` with evidence for a duplicate rather than mutating either note.

- [ ] **Step 6: Wire the pre-write gate to the unified decision**

For each proposed Write/Edit/MultiEdit target, first call `policy_status(vault_root, contract, require_source_sync=True)` for formal directories. If it fails, emit `policy_source_blocked` and do not call the pure note evaluator. Otherwise call `evaluate_note`; block on `block` or `repair`, allow only when capability authorization also succeeds, and record the complete decision plus policy digest. Inbox capture may use `require_source_sync=False` only when the event records `degraded=true` and the route remains non-canonical.

- [ ] **Step 7: Wire post-write observation to the same decision**

`post-write-processor.py` must not recompute a different route. Record the decision result, route rule, authority status, freshness result, source-sync status, quadrant, and snapshot digest in one `governance_post_write` event. Keep the existing link/freshness advisory counts.

- [ ] **Step 8: Run focused regression tests**

Run: `$env:PYTHONIOENCODING='utf-8'; py -3 -X utf8 -m unittest tests.unit.test_governance tests.unit.test_router tests.unit.test_validator tests.hook.test_governance_flow -v`

Expected: PASS, including all existing 30 policy fixture cases and the current capability boundary tests.

- [ ] **Step 9: Commit the unified decision change**

```text
git add hooks/lib/governance.py hooks/lib/router.py hooks/lib/validator.py hooks/pre-write-guard.py hooks/post-write-processor.py tests/unit/test_governance.py tests/unit/test_router.py tests/unit/test_validator.py tests/hook/test_governance_flow.py
git commit -m "feat: centralize governed note decisions"
```

### Task 4: Make capture and review low-friction without promoting uncertain notes

**Files:**
- Modify: `hooks/lib/context.py`
- Modify: `hooks/lib/router.py`
- Modify: `hooks/prompt-intent.py`
- Modify: `skills/writing/SKILL.md`
- Modify: `skills/lifecycle/SKILL.md`
- Create: `tests/hook/test_capture_review_flow.py`
- Modify: `tests/hook/test_recall_hooks.py`

**Interfaces:**
- Consumes: the unified decision from Task 3 and the four-quadrant functions from Task 1.
- Produces: one-question clarification metadata, explicit Capture versus canonical status, and a review item event without direct Vault writes.

- [ ] **Step 1: Add failing hook tests for the four interaction cases**

```python
def test_shared_known_capture_does_not_add_a_clarification_question(self):
    result = run_hook("prompt-intent.py", {
        "prompt": "记录 alpha 的决定",
        "context": {
            "target": "alpha",
            "background": "known",
            "deliverable": "capture",
            "boundary": "Inbox only",
        },
    })
    payload = json.loads(result.stdout)
    self.assertEqual(payload["obsidian_suite"]["quadrant"], "共同已知")
    self.assertNotIn("clarification_question", payload["obsidian_suite"])

def test_my_unknown_capture_asks_only_for_the_owner(self):
    result = run_hook("prompt-intent.py", {"prompt": "记录这个决定"})
    payload = json.loads(result.stdout)
    self.assertEqual(payload["obsidian_suite"]["quadrant"], "我的未知")
    self.assertEqual(payload["obsidian_suite"]["clarification_question"], "这条内容属于哪个 owner 或知识域？")

def test_uncertain_capture_is_marked_noncanonical(self):
    result = governance.evaluate_note(
        "00-Inbox/candidate.md",
        governed_note(confidence="0.40"),
        self.contract,
    )
    self.assertEqual(result["route"]["status"], "pending_review")
    self.assertEqual(result["authority"]["status"], "temporary")
```

- [ ] **Step 2: Run the new hook tests and verify failure**

Run: `py -3 -X utf8 -m unittest tests.hook.test_capture_review_flow -v`

Expected: failure because the prompt hook does not currently emit normalized quadrant or clarification metadata.

- [ ] **Step 3: Implement one-question clarification behavior**

Use `missing_context` to select only the first result-changing question. Do not ask when all target/background/deliverable/boundary fields are present. Do not ask for tags, backlinks, or MOC membership during Capture; those are system-side suggestions.

- [ ] **Step 4: Mark Capture and canonical authority separately**

Add `authority.status` to post-write observations with values `temporary`, `canonical_candidate`, `canonical`, `needs_repair`, or `exempt`. A file in `00-Inbox/unprocessed` is never reported as canonical merely because its frontmatter is valid.

- [ ] **Step 5: Update the writing and lifecycle skill instructions**

Document the fast path:

```text
capture -> classify -> validate -> canonical candidate or pending review
```

State explicitly that the user supplies content and intent, while the system derives links, freshness, MOC candidates, and review reasons. State that only owner ambiguity, rule conflict, formal-path schema failure, supersede, archive, or overwrite risk may interrupt the user.

- [ ] **Step 6: Run hook and documentation synchronization tests**

Run: `$env:PYTHONIOENCODING='utf-8'; py -3 -X utf8 -m unittest tests.hook.test_capture_review_flow tests.hook.test_recall_hooks tests.test_recall_docs_sync -v`

Expected: PASS with no new Vault files or writes.

- [ ] **Step 7: Commit the capture/review interaction change**

```text
git add hooks/lib/context.py hooks/lib/router.py hooks/prompt-intent.py skills/writing/SKILL.md skills/lifecycle/SKILL.md tests/hook/test_capture_review_flow.py tests/hook/test_recall_hooks.py
git commit -m "feat: separate capture from canonical review"
```

### Task 5: Produce explainable, canonical-first recall evidence

**Files:**
- Modify: `hooks/lib/recall.py`
- Modify: `hooks/lib/recall_ranker.py`
- Modify: `skills/recall/SKILL.md`
- Modify: `tests/unit/test_recall.py`
- Modify: `tests/unit/test_recall_ranker.py`
- Modify: `tests/integration/test_recall_real_vault.py`
- Modify: `tests/fixtures/recall_cases.json`

**Interfaces:**
- Consumes: `evaluate_note`, `context.classify_quadrant`, `freshness.find_conflicts`, existing INDEX/MOC snapshot metadata, and the current 8-note read budget.
- Produces: evidence items with authority and policy provenance, bounded discovery metadata, canonical-first filtering, and complete freshness/conflict/gap sections.

- [ ] **Step 1: Add failing evidence contract tests**

```python
def test_recall_evidence_explains_authority_and_policy(self):
    packet = recall.recall(self.vault_root, {
        "intent": "recall",
        "keywords": ["decision"],
        "owner": "alpha",
        "missing_context": [],
        "quadrant": "共同已知",
    })
    item = packet["canonical"][0]
    self.assertIn("authority_status", item)
    self.assertIn("policy_version", item)
    self.assertIn("policy_digest", item)
    self.assertIn("reason_codes", item)
    self.assertLessEqual(packet["read_budget"], 8)
```

- [ ] **Step 2: Run recall tests and verify missing fields fail**

Run: `py -3 -X utf8 -m unittest tests.unit.test_recall tests.unit.test_recall_ranker -v`

Expected: failure because evidence items currently omit authority status, policy provenance, and reason codes.

- [ ] **Step 3: Add authority and policy provenance to snapshot metadata**

For each Markdown note, retain the existing `content_sha256`, add validation status, route status, authority status, and the loaded policy version/digest. Do not add governance fields to the note frontmatter.

- [ ] **Step 4: Make ranking canonical-first without hiding historical evidence**

Rank current canonical candidates first. Keep stale, conflicted, superseded, and archived notes available only in `freshness`, `conflicts`, or an explicit historical evidence section unless the query requests history. Preserve stable path tie-breaking and the existing score breakdown.

- [ ] **Step 5: Fix the read-budget and discovery contract**

Return the actual bounded value in `packet["read_budget"]`, add `discovery` with the INDEX/MOC paths considered, and keep evidence candidates within `min(limit, READ_BUDGET)`. A recall with no canonical evidence must add `canonical` to `gaps` and must not fabricate a conclusion.

- [ ] **Step 6: Replace explicit-only conflict output with evidence-backed conflicts**

Use `freshness.find_conflicts` for the conflict section, include both paths, reasons, source fields, and dates, and keep the section deterministic. A conflict is never auto-merged or auto-superseded.

- [ ] **Step 7: Extend the benchmark cases**

Add cases for stale canonical versus current replacement, explicit conflict pairs, unknown owner, policy-drift evidence, missing canonical evidence, and complete four-quadrant context. Keep the release thresholds at Top-3 canonical accuracy `>= 0.90`, link precision `>= 0.85`, freshness accuracy `>= 0.95`, and `vault_writes == 0`.

- [ ] **Step 8: Update the recall skill contract**

Document that every answer relying on Vault knowledge must cite the evidence packet’s canonical path, authority status, freshness, conflicts, gaps, and ranking reasons. Keep the read-only and manifest-acceptance boundary explicit.

- [ ] **Step 9: Run the recall suite and commit**

Run: `$env:PYTHONIOENCODING='utf-8'; py -3 -X utf8 -m unittest tests.unit.test_recall tests.unit.test_recall_ranker tests.integration.test_recall_real_vault -v`

Expected: PASS, benchmark thresholds met, and zero Vault writes.

```text
git add hooks/lib/recall.py hooks/lib/recall_ranker.py skills/recall/SKILL.md tests/unit/test_recall.py tests/unit/test_recall_ranker.py tests/integration/test_recall_real_vault.py tests/fixtures/recall_cases.json
git commit -m "feat: add explainable canonical-first recall evidence"
```

### Task 6: Add a prioritized, read-only maintenance digest

**Files:**
- Create: `hooks/lib/maintenance.py`
- Modify: `hooks/post-write-processor.py`
- Modify: `hooks/stop-report.py`
- Modify: `skills/lifecycle/SKILL.md`
- Modify: `README.md`
- Create: `tests/unit/test_maintenance.py`
- Modify: `tests/hook/test_recall_hooks.py`
- Modify: `tests/hook/test_post_stop.py`

**Interfaces:**
- Consumes: the Task 3 unified decision, the Task 5 snapshot/evidence packet, `freshness.scan_freshness`, `freshness.find_conflicts`, `linker.suggest_links`, `moc.build_index_plan`, and event state.
- Produces: `build_maintenance_digest` with deterministic item IDs, priorities, evidence, recommendations, counts, policy status, and `read_only=True`.

- [ ] **Step 1: Add failing maintenance digest tests**

```python
def test_digest_prioritizes_conflict_over_low_risk_link_suggestions(self):
    digest = maintenance.build_maintenance_digest(self.vault_root, "2026-08-04", limit=10)
    self.assertTrue(digest["read_only"])
    self.assertEqual(digest["items"][0]["kind"], "conflict")
    self.assertIn("evidence", digest["items"][0])
    self.assertIn("recommended_action", digest["items"][0])
    self.assertTrue(all(item["requires_confirmation"] for item in digest["items"] if item["kind"] in {"conflict", "supersede", "archive"}))
```

- [ ] **Step 2: Run the focused test and verify failure**

Run: `py -3 -X utf8 -m unittest tests.unit.test_maintenance -v`

Expected: `ImportError: No module named 'maintenance'`.

- [ ] **Step 3: Implement deterministic item construction**

Use this priority order: conflict `100`, invalid canonical `90`, source-policy drift `85`, stale `80`, orphan or unresolved link `70`, duplicate `60`, MOC opportunity `30`, low-confidence enrichment `20`. Tie-break by normalized target path and reason code. Each item must include one concrete recommended action and a boolean `requires_confirmation`.

- [ ] **Step 4: Keep the digest read-only and bounded**

Do not call `apply_manifest`, `drop_capability`, `os.replace`, `shutil.move`, or any write API from `maintenance.py`. Cap returned items at `limit`, cap link suggestions at 5, and include the snapshot digest so the user can reject a stale proposal.

- [ ] **Step 5: Integrate post-write and stop reporting**

Post-write records target-level counts and the digest snapshot identity. Stop-report emits at most the top 10 items, the counts, source-policy status, and the number of unapplied proposals. It must not mutate state or the Vault.

- [ ] **Step 6: Document the maintenance rhythm**

Add the operational cadence:

```text
each write: route + validate + record policy digest
each recall: refresh freshness/conflicts/gaps in the evidence packet
daily or per session: show a small actionable queue
weekly: accept only high-value maintenance manifests
monthly: review repeated ambiguity and ignored warnings
```

- [ ] **Step 7: Run maintenance and hook tests, then commit**

Run: `$env:PYTHONIOENCODING='utf-8'; py -3 -X utf8 -m unittest tests.unit.test_maintenance tests.hook.test_recall_hooks tests.hook.test_post_stop -v`

Expected: PASS, with the test asserting the Vault file hashes are unchanged before and after digest construction.

```text
git add hooks/lib/maintenance.py hooks/post-write-processor.py hooks/stop-report.py skills/lifecycle/SKILL.md README.md tests/unit/test_maintenance.py tests/hook/test_recall_hooks.py tests/hook/test_post_stop.py
git commit -m "feat: add prioritized read-only maintenance digest"
```

### Task 7: Complete documentation parity, onboarding audit, and release gates

**Files:**
- Modify: `README.md`
- Modify: `skills/writing/SKILL.md`
- Modify: `skills/lifecycle/SKILL.md`
- Modify: `skills/link/SKILL.md`
- Modify: `skills/recall/SKILL.md`
- Modify: `tests/test_policy_sync.py`
- Modify: `tests/test_recall_docs_sync.py`
- Modify: `tests/integration/test_real_vault_audit.py`
- Modify: `tests/integration/test_recall_real_vault.py`
- Modify: `tests/fixtures/real_vault_expected.json`
- Create: `tests/integration/test_release_gates.py`

**Interfaces:**
- Consumes: all contracts from Tasks 1–6 and the configured real Vault only in read-only mode.
- Produces: documentation that matches executable behavior, an onboarding report that exposes real Vault remediation work, and a release test that prevents accidental writes.

- [ ] **Step 1: Add failing documentation and release-gate assertions**

```python
def test_docs_state_the_four_hard_guarantees(self):
    docs = "\n".join(
        Path(path).read_text(encoding="utf-8")
        for path in (README_PATH, WRITING_PATH, LIFECYCLE_PATH, LINK_PATH, RECALL_PATH)
    )
    for phrase in (
        "写入不污染",
        "召回不误导",
        "维护不失控",
        "可解释、可验证、可回滚",
    ):
        self.assertIn(phrase, docs)

def test_release_gate_records_zero_vault_writes(self):
    result = run_release_gate(self.vault_root)
    self.assertEqual(result["vault_writes"], 0)
    self.assertGreaterEqual(result["top3_accuracy"], 0.90)
    self.assertGreaterEqual(result["link_precision"], 0.85)
    self.assertGreaterEqual(result["freshness_accuracy"], 0.95)
```

- [ ] **Step 2: Run the focused tests and verify the new assertions fail**

Run: `$env:PYTHONIOENCODING='utf-8'; py -3 -X utf8 -m unittest tests.test_policy_sync tests.test_recall_docs_sync tests.integration.test_release_gates -v`

Expected: failure for the new adoption phrases and release-gate function.

- [ ] **Step 3: Update operational documentation**

Document the exact capture, review, recall, maintenance, manifest, capability, source-sync, read-budget, and rollback contracts. Include the fact that the configured Vault’s governance Markdown must carry the policy version metadata before formal writes are enabled.

- [ ] **Step 4: Add the release-gate runner**

Implement `run_release_gate(vault_root)` in the integration test helper path as a read-only composition of policy status, the 30-case policy set, the recall benchmark, freshness/link checks, and a before/after Vault snapshot. Return:

```python
{
    "policy_ok": False,
    "top3_accuracy": 1.0,
    "link_precision": 1.0,
    "freshness_accuracy": 1.0,
    "vault_writes": 0,
    "source_policy_errors": ["source_policy_version_drift:docs/FILE-CONTENT-SPEC.md:expected_1"],
}
```

The current configured Vault may remain blocked by source metadata, owner coverage, hard validation failures, or unresolved links; the report must expose those counts instead of treating the Vault as clean. Do not remediate those external files automatically.

- [ ] **Step 5: Run the full test and audit commands**

Run from `C:\Users\11245\.claude\worktrees\obsidian-suite-governance-kernel`:

```powershell
$env:PYTHONIOENCODING = 'utf-8'
py -3 -X utf8 -m unittest discover -s tests -t .
git diff --check
codegraph sync
```

Expected: 191 existing tests plus new tests pass, the existing Windows symlink-permission case remains the only skip, benchmark thresholds pass, source drift is reported explicitly, and `vault_writes` is zero.

- [ ] **Step 6: Perform user-controlled Vault onboarding**

After code release, the user—not the plugin—adds the governance metadata block to the configured Vault’s `docs/FILE-ROUTING-GUIDE.md` and `docs/FILE-CONTENT-SPEC.md`, then runs the read-only audit again. Formal maintenance stays blocked until both documents report the expected policy version and the user reviews the owner/validation remediation queue.

- [ ] **Step 7: Commit the documentation and release gates**

```text
git add README.md skills/writing/SKILL.md skills/lifecycle/SKILL.md skills/link/SKILL.md skills/recall/SKILL.md tests/test_policy_sync.py tests/test_recall_docs_sync.py tests/integration/test_real_vault_audit.py tests/integration/test_recall_real_vault.py tests/fixtures/real_vault_expected.json tests/integration/test_release_gates.py
git commit -m "docs: add second-brain adoption release gates"
```

## Final Verification Checklist

- [ ] `policy_status` reports policy version, digest, source-document status, and read-only mode.
- [ ] Every route has one winning rule or an explicit review/block outcome.
- [ ] Every canonical candidate has owner, content validation, lifecycle status, and provenance.
- [ ] Capture never promotes low-confidence or ambiguous content without review.
- [ ] Four-quadrant labels are canonical and legacy labels normalize deterministically.
- [ ] Recall returns canonical, related, freshness, conflicts, gaps, authority status, policy provenance, and ranking reasons.
- [ ] Recall respects the 8-note evidence budget and 5-link suggestion cap.
- [ ] Maintenance returns a bounded, prioritized, read-only queue with evidence and confirmation requirements.
- [ ] No direct maintenance writes exist outside accepted manifest/capability/transaction paths.
- [ ] Full test suite passes under explicit UTF-8 subprocess settings.
- [ ] Real Vault audit remains read-only and reports source drift, owner gaps, validation failures, stale notes, orphan links, and unresolved conflicts without silently fixing them.
- [ ] Release gates meet Top-3 canonical accuracy `>= 0.90`, link precision `>= 0.85`, freshness accuracy `>= 0.95`, and zero Vault writes.

## Self-Review Against the Approved Spec

| Approved design requirement | Plan coverage |
|---|---|
| First-principles authority/utility separation | Global constraints, Task 2, Task 3, Task 5 |
| Routing and content responsibilities | Task 2 policy rules, Task 3 unified decision |
| Capture, validation, canonical, stale, conflict, archive lifecycle | Tasks 3–6 |
| Four-quadrant interaction protocol | Tasks 1 and 4 |
| Low-friction daily use | Task 4 |
| Explainable recall | Task 5 |
| Actionable maintenance | Task 6 |
| Policy/source synchronization | Task 2 and Task 7 |
| Capability-scoped reversible writes | Global constraints, Task 3, Task 6, Task 7 |
| Metrics, benchmarks, and release gates | Tasks 5 and 7 |

The plan intentionally does not include automatic Vault remediation. The configured Vault currently reports source-policy drift, unknown-owner coverage gaps, hard validation failures, orphan notes, and unresolved wikilinks; those are user-reviewed onboarding findings, not data to be silently rewritten by implementation code.
