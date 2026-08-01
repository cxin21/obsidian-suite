r"""Machine-testable facade for the ``obsidian-suite:link`` skill.

The skill emits **ranked** candidate wikilink suggestions for a note
that has just been classified by ``obsidian-suite:lifecycle``. This
module exposes the suggestion-building + rendering surface as plain
functions so scenario tests can replay the skill's prescribed
behavior without re-implementing any semantic decisions in the SKILL
prose.

Hard rules pinned by ``task-P10.2-brief.md``:

* Never edits the target by default. The skill writes an artifact to
  ``00-Inbox/processed/.link-suggestions-YYYY-MM-DD.md``; the operator
  approves insertions separately.
* The artifact is bound to a single vault-relative target (the source
  note whose backlinks are being suggested) so two parallel runs
  cannot collide on the same artifact path.
* :class:`LinkSuggestion` carries ``rationale`` AND ``confidence``;
  existing wikilinks in the source body are excluded from the
  candidate set.
* Controlled-update insertions (operator-approved) require the source
  SHA to match the recorded ``source_sha256``; a mismatch surfaces
  ``OSW-401``.

Diagnostic codes owned by this layer:

* ``OSK-101`` — no candidates + explanation required (the artifact
  must still be written so the operator can see the empty result).
* ``OSK-102`` — source-hash mismatch on a controlled update.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

# ---------------------------------------------------------------------------
# Diagnostic codes owned by the link prose facade
# ---------------------------------------------------------------------------

OSK_101: str = "OSK-101"  # no candidates + explanation required
OSK_102: str = "OSK-102"  # source-hash mismatch on controlled update

# ---------------------------------------------------------------------------
# DTOs
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LinkSuggestion:
    """A single ranked candidate for the source note.

    Attributes:
        target:      vault-relative POSIX path of the candidate note.
        rationale:   short prose explaining why the candidate matches.
        confidence:  ``0.0``–``1.0``; rank candidates by descending
                     confidence in the rendered artifact.
    """

    target: str
    rationale: str
    confidence: float


@dataclass(frozen=True)
class LinkSuggestionsArtifact:
    """The full artifact for a single source note.

    Attributes:
        target:     vault-relative path of the source note whose
                    backlinks are being suggested. The artifact path is
                    ``bound`` to this target so two parallel runs do
                    not collide.
        created:    date stamp baked into the frontmatter.
        suggestions: ranked (descending confidence) candidate list.
        explanation: human-readable note for the operator (e.g. why no
                    candidates were found). Required when
                    ``suggestions`` is empty so the operator does not
                    have to guess.
    """

    target: str
    created: date
    suggestions: tuple[LinkSuggestion, ...]
    explanation: str = ""

    @property
    def is_empty(self) -> bool:
        """Return True when there are no suggestions to render."""
        return len(self.suggestions) == 0


# ---------------------------------------------------------------------------
# Candidate filtering
# ---------------------------------------------------------------------------

_WIKILINK_RE = re.compile(r"\[\[([^\]\|#]+)(?:#[^\]|]+)?(?:\|[^\]]+)?\]\]")


def extract_existing_wikilink_targets(body: str) -> frozenset[str]:
    """Return the set of wikilink targets already present in ``body``.

    The match is intentionally liberal — links like ``[[30-Resources/X]]``,
    ``[[X#Heading]]``, and ``[[X|alias]]`` all reduce to ``"X"`` so the
    skill can dedupe existing backlinks from suggestions.

    Returns an empty set for an empty / non-string body.
    """
    if not isinstance(body, str) or not body:
        return frozenset()
    return frozenset(_WIKILINK_RE.findall(body))


def _strip_md(target: str) -> str:
    """Return ``target`` with a trailing ``.md`` suffix stripped.

    Wikilinks are typically written without ``.md`` (``[[X]]``), while
    artifact candidate targets are written with it. Normalizing both
    shapes to the same form lets the existing-link exclusion work
    regardless of how the caller spelled the target.
    """
    if not isinstance(target, str):
        return target
    return target[:-3] if target.endswith(".md") else target


def rank_candidates(
    candidates: Iterable[LinkSuggestion],
    *,
    existing_targets: Iterable[str] = (),
    min_confidence: float = 0.0,
) -> tuple[LinkSuggestion, ...]:
    """Rank, filter, and dedupe candidate suggestions.

    The pipeline:

    1. Drop candidates below ``min_confidence``.
    2. Drop candidates whose target already exists as a wikilink in the
       source body (after normalizing both shapes to strip a trailing
       ``.md`` so ``[[X]]`` and ``X.md`` both match).
    3. Drop duplicates (keep the highest-confidence occurrence).
    4. Sort by descending ``confidence`` (stable order on ties).
    """
    blocked = frozenset(_strip_md(t) for t in existing_targets)
    best: dict[str, LinkSuggestion] = {}
    for candidate in candidates:
        if candidate.confidence < min_confidence:
            continue
        if _strip_md(candidate.target) in blocked:
            continue
        existing = best.get(candidate.target)
        if existing is None or candidate.confidence > existing.confidence:
            best[candidate.target] = candidate
    return tuple(sorted(best.values(), key=lambda c: c.confidence, reverse=True))


def build_link_suggestions_artifact(
    *,
    target: str,
    candidates: Iterable[LinkSuggestion],
    existing_targets: Iterable[str] = (),
    explanation: str = "",
    created: date | None = None,
    min_confidence: float = 0.0,
) -> LinkSuggestionsArtifact:
    """Build a :class:`LinkSuggestionsArtifact` for ``target``.

    When the ranked list is empty AND ``explanation`` is empty, the
    facade raises :class:`ValueError` with the ``OSK-101`` diagnostic
    code so the operator cannot accidentally publish a silent empty
    artifact. When the ranked list is empty AND ``explanation`` is set,
    the artifact is emitted with the explanation baked into the body.
    """
    if created is None:
        created = date.today()
    ranked = rank_candidates(
        candidates,
        existing_targets=existing_targets,
        min_confidence=min_confidence,
    )
    if not ranked and not explanation:
        raise ValueError(
            f"{OSK_101}: no candidates and no explanation; an empty artifact "
            "must carry an explanation so the operator does not have to "
            "guess why the link run produced nothing."
        )
    return LinkSuggestionsArtifact(
        target=target,
        created=created,
        suggestions=ranked,
        explanation=explanation,
    )


# ---------------------------------------------------------------------------
# Artifact rendering
# ---------------------------------------------------------------------------


def _yaml_dump(mapping: dict[str, object]) -> str:
    """Render a mapping as stable YAML."""
    import yaml

    return yaml.safe_dump(
        mapping,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
    )


def _artifact_filename(target: str, day: date) -> str:
    """Return ``.link-suggestions-YYYY-MM-DD-<slug>.md`` for ``target``.

    The slug is the basename of ``target`` with a trailing ``.md``
    stripped and any non-``[a-z0-9-]`` character replaced with ``-``.
    This keeps the artifact path bound to the source note (see the
    ``test_target_bound_artifact_path_used`` brief).
    """
    import unicodedata

    name = Path(target).stem
    name = unicodedata.normalize("NFKC", name).casefold()
    name = re.sub(r"[^a-z0-9一-鿿\-]+", "-", name).strip("-")
    if not name:
        name = "note"
    return f".link-suggestions-{day.isoformat()}-{name}.md"


def artifact_path_for(target: str, day: date, processed_dir: Path) -> Path:
    """Return the vault-relative processed path for a target.

    The path is always under ``<processed_dir>/.link-suggestions-YYYY-MM-DD-<slug>.md``,
    which matches :data:`hooks.lib.canonical_path.ARTIFACT_FILENAME_PATTERNS`
    so :func:`hooks.lib.canonical_path.classify` treats it as an
    artifact.
    """
    return processed_dir / _artifact_filename(target, day)


def render_link_suggestions(artifact: LinkSuggestionsArtifact) -> str:
    """Render a :class:`LinkSuggestionsArtifact` to a complete artifact string.

    The body lists each candidate as a bullet with target, confidence,
    and rationale. Empty artifacts include the explanation so the
    operator can see why the run produced nothing.
    """
    mapping = {
        "artifact": "obsidian-suite",
        "kind": "link-suggestions",
        "target": artifact.target,
        "created": artifact.created.isoformat(),
    }
    yaml_block = _yaml_dump(mapping)
    lines: list[str] = []
    if artifact.suggestions:
        for candidate in artifact.suggestions:
            lines.append(
                f"- target: {candidate.target} " f"(confidence={candidate.confidence:.2f})"
            )
            lines.append(f"  rationale: {candidate.rationale}")
    elif artifact.explanation:
        lines.append(f"<!-- {OSK_101}: {artifact.explanation} -->")
        lines.append(artifact.explanation)
    body = "\n".join(lines) + "\n" if lines else ""
    return f"---\n{yaml_block}---\n{body}"


# ---------------------------------------------------------------------------
# Controlled update (operator-approved insertion)
# ---------------------------------------------------------------------------


def _sha256(text: str) -> str:
    """Return the SHA-256 of ``text`` encoded as UTF-8."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def controlled_update_check(
    *,
    source_body: str,
    expected_source_sha256: str,
    proposed_new_body: str,
) -> str:
    """Return the SHA-256 of ``proposed_new_body`` if the source matches.

    Used by the operator-approved insertion path: the source body must
    still match the ``source_sha256`` recorded on the artifact (the
    file was not edited out from under the link run). A mismatch
    raises :class:`PermissionError` with the ``OSK-102`` code so the
    PreToolUse:Write guard can deny the Write with the right
    diagnostic.

    Returns:
        the SHA-256 of ``proposed_new_body`` on success.

    Raises:
        PermissionError: ``OSK-102`` source-hash mismatch.
    """
    if _sha256(source_body) != expected_source_sha256:
        raise PermissionError(OSK_102)
    return _sha256(proposed_new_body)


__all__ = [
    "OSK_101",
    "OSK_102",
    "LinkSuggestion",
    "LinkSuggestionsArtifact",
    "artifact_path_for",
    "build_link_suggestions_artifact",
    "controlled_update_check",
    "extract_existing_wikilink_targets",
    "rank_candidates",
    "render_link_suggestions",
]
