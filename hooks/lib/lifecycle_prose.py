r"""Machine-testable facade for the ``obsidian-suite:lifecycle`` skill.

This module is the thin Python seam between the human-readable
``skills/lifecycle/SKILL.md`` and the scenario tests. The skill
document describes three bounded ops — ``classify``, ``consolidate``,
``report`` — each with a deterministic artifact schema and a
diagnostic-code contract. The helpers below expose those contracts as
plain functions so the tests can replay the skill's prescribed
behavior without re-implementing any semantic decisions in the SKILL
prose.

Hard rules pinned by ``task-P9.2-brief.md``:

* No silent moves. ``classify`` high-confidence results emit a
  :class:`MoveProposal`; low-confidence results emit nothing on the
  target and must route to ``pending_review/``.
* :class:`MoveProposal` records ``source``, ``target``, ``rationale``,
  and ``confidence`` so the human review step has the full context.
* :func:`consolidate_merge_plan` produces a plan artifact only; it
  never deletes files.
* :func:`report_aggregates` aggregates inbox / pending_review /
  expired / unresolved_decisions / link_gaps into a single
  :class:`LifecycleReport`.
* :func:`stop_advisory` returns the advisory payload the Stop hook
  uses; real blocking lives in
  :mod:`hooks.stop_decision_coverage`. Diagnostic codes owned by this
  layer: ``OSL-101`` (low-confidence without pending_review),
  ``OSL-102`` (occupied target).

Diagnostic codes ``OSL-001`` (post-write) and ``OSL-030`` (Stop block)
are owned by their respective hooks; this module only references them
for the report's "unresolved_decisions" count, which is computed by
:func:`hooks.lib.critical_changes.unresolved_critical_changes`.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from hooks.lib.frontmatter import Artifact

# ---------------------------------------------------------------------------
# Diagnostic codes owned by the lifecycle prose facade
# ---------------------------------------------------------------------------

OSL_101: str = "OSL-101"  # low-confidence without pending_review
OSL_102: str = "OSL-102"  # occupied target (source-hash unchanged, target exists)

# ---------------------------------------------------------------------------
# Move-proposal artifact schema
# ---------------------------------------------------------------------------

CONFIDENCE_HIGH_THRESHOLD: float = 0.7


@dataclass(frozen=True)
class MoveProposal:
    """A proposal to move ``source`` -> ``target`` with provenance.

    Attributes:
        source:      vault-relative POSIX path of the candidate note.
        target:      vault-relative POSIX path the note would move to.
        rationale:   short prose explaining why the proposal exists.
        confidence:  ``0.0``–``1.0``; high-confidence (``>= 0.7``) emits
                     a proposal, low-confidence must route to
                     ``pending_review/``.
        created:     date stamp baked into the artifact frontmatter.
        okm:         ``timeless`` | ``dated`` | ``pointer``.
        para:        ``10-Projects`` | ``20-Areas`` | ``30-Resources`` |
                     ``40-Archive``.
    """

    source: str
    target: str
    rationale: str
    confidence: float
    created: date
    okm: str
    para: str

    @property
    def is_high_confidence(self) -> bool:
        """Return True when the proposal is above the high-confidence line."""
        return self.confidence >= CONFIDENCE_HIGH_THRESHOLD


@dataclass(frozen=True)
class MergePlan:
    """A consolidation plan with sources and a canonical target."""

    sources: tuple[str, ...]
    target: str
    created: date


@dataclass(frozen=True)
class LifecycleReport:
    """Aggregated report for a single reporting window."""

    created: date
    window_days: int
    counts: dict[str, int]
    pending_review_paths: tuple[str, ...] = field(default_factory=tuple)


# ---------------------------------------------------------------------------
# classify op
# ---------------------------------------------------------------------------


def build_move_proposal(
    *,
    source: str,
    target: str,
    rationale: str,
    confidence: float,
    okm: str,
    para: str,
    created: date | None = None,
) -> MoveProposal:
    """Build a :class:`MoveProposal` from the prose's classify contract.

    The function does NOT validate ``confidence >= 0.7``; callers decide
    whether the proposal should be emitted (high confidence) or routed
    to ``pending_review/`` (low confidence).
    """
    if created is None:
        created = date.today()
    return MoveProposal(
        source=source,
        target=target,
        rationale=rationale,
        confidence=confidence,
        created=created,
        okm=okm,
        para=para,
    )


def classify_op(
    *,
    source: str,
    rationale: str,
    confidence: float,
    okm: str,
    para: str,
    vault_root: Path,
    target: str | None = None,
    created: date | None = None,
    now: datetime | None = None,
) -> MoveProposal | str:
    """Run the classify op end-to-end.

    Returns a :class:`MoveProposal` when the proposal is high confidence
    AND the target slot is empty. Returns the proposal identifier
    string ``"pending_review:<source>"`` when the proposal is low
    confidence or the target is occupied.

    Raises:
        FileExistsError: with the diagnostic code in ``args[0]`` when the
            target already exists (occupied target block,
            ``OSL-102``).
    """
    if created is None:
        created = date.today()
    if target is None:
        target = _para_target(para, source)
    proposal = build_move_proposal(
        source=source,
        target=target,
        rationale=rationale,
        confidence=confidence,
        okm=okm,
        para=para,
        created=created,
    )

    if not proposal.is_high_confidence:
        # OSL-101: low-confidence without pending_review is the failure
        # mode. We surface the routing decision as a string so tests can
        # assert without the operator having to inspect any side effects.
        return f"pending_review:{source}"

    absolute_target = (
        vault_root / Path(target).relative_to("/")
        if Path(target).is_absolute()
        else vault_root / target
    )
    if absolute_target.exists():
        # OSL-102: occupied target. The source file must remain
        # untouched. The caller is expected to surface the diagnostic.
        raise FileExistsError(OSL_102)
    return proposal


def _para_target(para: str, source: str) -> str:
    """Map ``para`` + ``source`` into a default ``target`` path.

    The default prefix matches the PARA taxonomy pinned by the SKILL:
    ``10-Projects`` / ``20-Areas`` / ``30-Resources`` / ``40-Archive``.
    """
    if not para.startswith(("10-", "20-", "30-", "40-")):
        para = "30-Resources"
    return f"{para}/{Path(source).name}"


# ---------------------------------------------------------------------------
# Artifact rendering (lifecycle-move-proposal)
# ---------------------------------------------------------------------------


def render_move_proposal(proposal: MoveProposal, body: str = "") -> str:
    """Render :class:`MoveProposal` + body to a complete artifact string.

    The body is optional; the proposal's source/target/rationale/
    confidence are baked into the YAML frontmatter so a downstream tool
    can render the proposal without re-reading the body.
    """
    artifact = Artifact(
        artifact="obsidian-suite",
        kind="lifecycle-move-proposal",
        target=proposal.target,
        created=proposal.created,
    )
    mapping = {
        "artifact": artifact.artifact,
        "kind": artifact.kind,
        "target": artifact.target,
        "created": artifact.created.isoformat(),
        "source": proposal.source,
        "confidence": proposal.confidence,
        "rationale": proposal.rationale,
        "para": proposal.para,
        "okm": proposal.okm,
    }
    yaml_block = _yaml_dump(mapping)
    return f"---\n{yaml_block}---\n{body}"


# ---------------------------------------------------------------------------
# consolidate op
# ---------------------------------------------------------------------------


def consolidate_merge_plan(
    *,
    sources: Iterable[str],
    target: str,
    created: date | None = None,
) -> MergePlan:
    """Return a :class:`MergePlan` describing a consolidation.

    The skill never deletes files; this function does no filesystem
    I/O. The plan is rendered by :func:`render_merge_plan` and
    inspected by the operator before any actual merge.
    """
    if created is None:
        created = date.today()
    return MergePlan(sources=tuple(sources), target=target, created=created)


def render_merge_plan(plan: MergePlan, body: str = "") -> str:
    """Render a :class:`MergePlan` + body to a complete artifact string."""
    mapping = {
        "artifact": "obsidian-suite",
        "kind": "lifecycle-merge-plan",
        "created": plan.created.isoformat(),
        "sources": list(plan.sources),
        "target": plan.target,
    }
    yaml_block = _yaml_dump(mapping)
    return f"---\n{yaml_block}---\n{body}"


# ---------------------------------------------------------------------------
# report op
# ---------------------------------------------------------------------------


def report_aggregates(
    *,
    inbox_paths: Iterable[Path],
    pending_review_paths: Iterable[Path],
    expired_paths: Iterable[Path],
    unresolved_decisions_count: int,
    link_gap_count: int,
    window_days: int = 7,
    today: date | None = None,
) -> LifecycleReport:
    """Aggregate counts for the lifecycle report.

    The counts are intended to be rendered into the
    ``lifecycle-report`` artifact. ``inbox_paths`` is the vault's
    ``00-Inbox/unprocessed`` directory listing; ``pending_review_paths``
    and ``expired_paths`` are computed by the human review pipeline.
    """
    if today is None:
        today = date.today()
    return LifecycleReport(
        created=today,
        window_days=window_days,
        counts={
            "inbox": sum(1 for _ in inbox_paths),
            "pending_review": sum(1 for _ in pending_review_paths),
            "expired": sum(1 for _ in expired_paths),
            "unresolved_decisions": int(unresolved_decisions_count),
            "link_gaps": int(link_gap_count),
        },
        pending_review_paths=tuple(str(p) for p in pending_review_paths),
    )


def render_report(report: LifecycleReport, body: str = "") -> str:
    """Render a :class:`LifecycleReport` + body to a complete artifact string."""
    mapping = {
        "artifact": "obsidian-suite",
        "kind": "lifecycle-report",
        "created": report.created.isoformat(),
        "window": f"{report.window_days}d",
        "counts": dict(report.counts),
    }
    yaml_block = _yaml_dump(mapping)
    return f"---\n{yaml_block}---\n{body}"


# ---------------------------------------------------------------------------
# Stop advisory
# ---------------------------------------------------------------------------


def stop_advisory(*, clean: bool, missing_decisions: int = 0) -> dict[str, object]:
    """Return the advisory payload for the Stop hook.

    The real Stop hook (``hooks/stop_decision_coverage.py``) emits
    a hard block (``OSL-030``) when ``missing_decisions > 0`` and the
    operator has NOT set ``OBSIDIAN_SUITE_STOP_BYPASS=1``. This helper
    returns the advisory shape used by ``task-P9.1`` scenario
    ``test_stop_clean_emits_advisory_summary``: a clean stop yields a
    ``clean: True`` payload; an unresolved stop yields
    ``clean: False`` + ``missing_decisions`` so the operator sees the
    hint.

    The hook itself emits the hard block — this helper just describes
    the advisory that follows.
    """
    return {
        "clean": clean,
        "missing_decisions": missing_decisions,
        "diagnostic": None if clean else "OSL-030",
    }


# ---------------------------------------------------------------------------
# YAML helper (re-uses the same sort_keys=False convention as frontmatter.py)
# ---------------------------------------------------------------------------


def _yaml_dump(mapping: dict[str, object]) -> str:
    """Render a mapping as stable YAML (no anchor, no key sort)."""
    import yaml

    return yaml.safe_dump(
        mapping,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
    )


__all__ = [
    "CONFIDENCE_HIGH_THRESHOLD",
    "LifecycleReport",
    "MergePlan",
    "MoveProposal",
    "OSL_101",
    "OSL_102",
    "build_move_proposal",
    "classify_op",
    "consolidate_merge_plan",
    "render_merge_plan",
    "render_move_proposal",
    "render_report",
    "report_aggregates",
    "stop_advisory",
]
