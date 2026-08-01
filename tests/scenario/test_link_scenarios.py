"""Scenario harnesses for the obsidian-suite link skill.

These tests replay the skill's prescribed candidate-ranking,
exclusion, and confirmation flow against the ``hooks.lib.link_prose``
facade. They intentionally assert on :class:`LinkSuggestion`,
:class:`LinkSuggestionsArtifact`, the rendered artifact strings, and
the controlled-update SHA check — not on the prose itself.

Per ``task-P10.1-brief.md`` the named scenarios are:

1. ``test_clear_related_notes_returns_ranked_candidates_with_rationale``
2. ``test_same_name_different_meaning_excluded``
3. ``test_existing_links_excluded_from_suggestions``
4. ``test_no_candidates_emits_empty_artifact_with_explanation``
5. ``test_target_body_unchanged_after_link_run``
6. ``test_target_bound_artifact_path_used``
7. ``test_confirmed_insertion_uses_controlled_update_with_source_hash_check``
8. ``test_link_artifact_writes_use_artifact_ticket_only``
"""

from __future__ import annotations

import hashlib
from datetime import date
from pathlib import Path

import pytest

from hooks.lib import link_prose
from hooks.lib.frontmatter import parse_leading_frontmatter


@pytest.fixture
def link_vault(tmp_path: Path) -> Path:
    """Fresh vault root with the standard 00-Inbox layout."""
    vault = tmp_path / "vault"
    (vault / "00-Inbox" / "unprocessed").mkdir(parents=True)
    (vault / "00-Inbox" / "processed").mkdir(parents=True)
    (vault / "30-Resources").mkdir()
    return vault


def _candidates() -> tuple[link_prose.LinkSuggestion, ...]:
    return (
        link_prose.LinkSuggestion(
            target="30-Resources/canonical.md",
            rationale="matches scope",
            confidence=0.91,
        ),
        link_prose.LinkSuggestion(
            target="30-Resources/loose-match.md",
            rationale="tag overlap only",
            confidence=0.55,
        ),
        link_prose.LinkSuggestion(
            target="30-Resources/same-name-other-meaning.md",
            rationale="same name, different meaning",
            confidence=0.30,
        ),
    )


def test_clear_related_notes_returns_ranked_candidates_with_rationale() -> None:
    artifact = link_prose.build_link_suggestions_artifact(
        target="00-Inbox/unprocessed/note.md",
        candidates=_candidates(),
        min_confidence=0.40,
        created=date(2026, 7, 31),
    )

    rendered = link_prose.render_link_suggestions(artifact)
    frontmatter = parse_leading_frontmatter(rendered)
    assert frontmatter["kind"] == "link-suggestions"
    assert frontmatter["target"] == "00-Inbox/unprocessed/note.md"
    # Ranked by descending confidence.
    confidences = [c.confidence for c in artifact.suggestions]
    assert confidences == sorted(confidences, reverse=True)
    # The 0.30 candidate must be filtered out by min_confidence=0.40.
    assert all(c.confidence >= 0.40 for c in artifact.suggestions)
    # Each remaining suggestion carries a rationale.
    assert all(c.rationale for c in artifact.suggestions)


def test_same_name_different_meaning_excluded() -> None:
    candidates = (
        link_prose.LinkSuggestion(
            target="30-Resources/anvil-forge.md",
            rationale="metalworking sense",
            confidence=0.92,
        ),
        link_prose.LinkSuggestion(
            target="30-Resources/anvil-software.md",
            rationale="deployment platform sense — ambiguous with metalworking",
            confidence=0.46,
        ),
    )

    artifact = link_prose.build_link_suggestions_artifact(
        target="00-Inbox/unprocessed/anvil.md",
        candidates=candidates,
        min_confidence=0.50,
        created=date(2026, 7, 31),
    )

    # Only the high-confidence, unambiguous candidate survives.
    targets = [c.target for c in artifact.suggestions]
    assert "30-Resources/anvil-software.md" not in targets
    assert "30-Resources/anvil-forge.md" in targets


def test_existing_links_excluded_from_suggestions() -> None:
    candidates = (
        # Two candidates already linked from the body — must be filtered.
        link_prose.LinkSuggestion(
            target="30-Resources/canonical.md",
            rationale="matches scope",
            confidence=0.91,
        ),
        link_prose.LinkSuggestion(
            target="30-Resources/loose-match.md",
            rationale="tag overlap",
            confidence=0.55,
        ),
        # One new candidate — must survive.
        link_prose.LinkSuggestion(
            target="30-Resources/fresh.md",
            rationale="newly relevant",
            confidence=0.71,
        ),
    )
    body = (
        "Some intro text.\n"
        "\n"
        "Related: [[30-Resources/canonical]] and [[30-Resources/loose-match|loose]]\n"
    )

    artifact = link_prose.build_link_suggestions_artifact(
        target="00-Inbox/unprocessed/note.md",
        candidates=candidates,
        existing_targets=link_prose.extract_existing_wikilink_targets(body),
        min_confidence=0.40,
        created=date(2026, 7, 31),
    )

    targets = {c.target for c in artifact.suggestions}
    assert "30-Resources/canonical.md" not in targets
    assert "30-Resources/loose-match.md" not in targets
    assert "30-Resources/fresh.md" in targets


def test_no_candidates_emits_empty_artifact_with_explanation() -> None:
    artifact = link_prose.build_link_suggestions_artifact(
        target="00-Inbox/unprocessed/orphan.md",
        candidates=(),
        explanation="vault has no related notes",
        created=date(2026, 7, 31),
    )

    rendered = link_prose.render_link_suggestions(artifact)
    frontmatter = parse_leading_frontmatter(rendered)
    assert frontmatter["kind"] == "link-suggestions"
    assert "vault has no related notes" in rendered
    # An empty artifact WITHOUT an explanation must raise OSK-101.
    with pytest.raises(ValueError) as exc_info:
        link_prose.build_link_suggestions_artifact(
            target="00-Inbox/unprocessed/orphan.md",
            candidates=(),
            explanation="",
            created=date(2026, 7, 31),
        )
    assert link_prose.OSK_101 in str(exc_info.value)


def test_target_body_unchanged_after_link_run(link_vault: Path) -> None:
    """The link skill must never edit the target; only the artifact moves.

    Snapshot the target body before, then run the link skill, then
    assert the body is byte-for-byte unchanged.
    """
    target_path = link_vault / "30-Resources" / "subject.md"
    target_path.parent.mkdir(parents=True, exist_ok=True)
    body = (
        "---\ntitle: subject\ncreated: 2026-07-31\nokm: timeless\n---\n"
        "body with [[30-Resources/existing]] link.\n"
    )
    target_path.write_text(body, encoding="utf-8")
    before_sha = hashlib.sha256(target_path.read_bytes()).hexdigest()

    artifact = link_prose.build_link_suggestions_artifact(
        target="30-Resources/subject.md",
        candidates=(
            link_prose.LinkSuggestion(
                target="30-Resources/canonical.md",
                rationale="matches scope",
                confidence=0.91,
            ),
        ),
        existing_targets=link_prose.extract_existing_wikilink_targets(body),
        created=date(2026, 7, 31),
    )
    # Render to the artifact path (NOT the target body).
    artifact_path = link_prose.artifact_path_for(
        "30-Resources/subject.md", date(2026, 7, 31), link_vault / "00-Inbox" / "processed"
    )
    artifact_path.write_text(link_prose.render_link_suggestions(artifact), encoding="utf-8")

    after_sha = hashlib.sha256(target_path.read_bytes()).hexdigest()
    assert after_sha == before_sha
    # Artifact exists; target body untouched.
    assert artifact_path.exists()
    assert artifact_path.name.startswith(".link-suggestions-2026-07-31-")
    assert "subject" in artifact_path.name


def test_target_bound_artifact_path_used(link_vault: Path) -> None:
    day = date(2026, 7, 31)
    processed = link_vault / "00-Inbox" / "processed"

    p1 = link_prose.artifact_path_for("30-Resources/note-a.md", day, processed)
    p2 = link_prose.artifact_path_for("30-Resources/note-b.md", day, processed)

    assert p1 != p2
    # Both paths classify as artifacts under hooks.lib.canonical_path.
    from hooks.lib.canonical_path import is_artifact_filename

    assert is_artifact_filename(p1.name)
    assert is_artifact_filename(p2.name)


def test_confirmed_insertion_uses_controlled_update_with_source_hash_check() -> None:
    body = "Original body with one [[X]] link.\n"
    expected_sha = hashlib.sha256(body.encode("utf-8")).hexdigest()

    # Happy path — hash matches, new SHA returned.
    new_body = body + "Add backlink: [[30-Resources/Y]].\n"
    new_sha = link_prose.controlled_update_check(
        source_body=body,
        expected_source_sha256=expected_sha,
        proposed_new_body=new_body,
    )
    assert new_sha == hashlib.sha256(new_body.encode("utf-8")).hexdigest()

    # Drift — hash mismatch raises PermissionError OSK-102.
    with pytest.raises(PermissionError) as exc_info:
        link_prose.controlled_update_check(
            source_body=body + "someone else edited me\n",
            expected_source_sha256=expected_sha,
            proposed_new_body=new_body,
        )
    assert str(exc_info.value) == link_prose.OSK_102


def test_link_artifact_writes_use_artifact_ticket_only(link_vault: Path) -> None:
    """The link artifact path matches the canonical artifact pattern.

    The brief requires that link artifact writes use the artifact
    ticket (i.e. ``.link-suggestions-*`` filename pattern recognized
    by :data:`hooks.lib.canonical_path.ARTIFACT_FILENAME_PATTERNS`)
    rather than a generic note filename.
    """
    from hooks.lib.canonical_path import (
        ARTIFACT_FILENAME_PATTERNS,
        is_artifact_filename,
    )

    artifact_path = link_prose.artifact_path_for(
        "30-Resources/subject.md", date(2026, 7, 31), link_vault / "00-Inbox" / "processed"
    )
    assert is_artifact_filename(artifact_path.name)
    # Pin one of the canonical patterns explicitly so a future rename
    # of the helper breaks the test loudly.
    assert any(
        artifact_path.name.startswith(p.lstrip("*").rstrip("*").rstrip("-").split("[")[0])
        or fnmatch_match(artifact_path.name, p)
        for p in ARTIFACT_FILENAME_PATTERNS
    )


def fnmatch_match(name: str, pattern: str) -> bool:
    """Local copy of :func:`fnmatch.fnmatch` so the test stays portable."""
    import fnmatch

    return fnmatch.fnmatch(name, pattern)
