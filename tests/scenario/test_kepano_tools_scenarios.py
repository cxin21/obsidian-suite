"""Scenario harnesses for the obsidian-suite kepano-tools hub.

These tests replay the hub's prescribed routing behavior against the
``hooks.lib.kepano_prose`` facade. They assert on the routing matrix,
the no-implementation guard, the ambiguous/unknown fallback shapes,
and the deterministic instruction text the hub surfaces — not on
the prose itself.

Per ``task-P11.1-brief.md`` the named scenarios are:

1. ``test_route_table_complete`` — five entries, one per kepano tool.
2. ``test_no_duplicate_implementation_files`` — repo must not contain
   ``hooks/lib/defuddle*``, ``hooks/lib/json_canvas*``, etc.
3. ``test_routes_emit_skill_invocation_block`` — skill produces an
   instruction to invoke ``obsidian:defuddle`` (etc.) rather than
   executing the tool.
4. ``test_ambiguous_input_prompts_user``.
5. ``test_unknown_intent_falls_through_with_diagnostic``.
"""

from __future__ import annotations

from pathlib import Path

from hooks.lib import kepano_prose

#: The five underlying ``obsidian:*`` skills the hub routes to. The
#: hub's no-implementation clause mandates that none of these are
#: implemented as Python modules under ``hooks/lib/``.
_UNDERLYING_SKILLS: tuple[str, ...] = (
    "defuddle",
    "json_canvas",
    "obsidian_bases",
    "obsidian_cli",
    "obsidian_markdown",
)


def test_route_table_complete() -> None:
    skills = {r.skill for r in kepano_prose.ROUTE_TABLE}
    kinds = {r.kind for r in kepano_prose.ROUTE_TABLE}

    assert len(kepano_prose.ROUTE_TABLE) == 5
    expected_skills = {
        "obsidian:defuddle",
        "obsidian:json-canvas",
        "obsidian:obsidian-bases",
        "obsidian:obsidian-cli",
        "obsidian:obsidian-markdown",
    }
    assert skills == expected_skills
    # Each row has a unique kind so downstream tests can pick by kind.
    assert kinds == {"html", "canvas", "bases", "vault_cli", "markdown"}


def test_no_duplicate_implementation_files(repo_root: Path) -> None:
    """The hub must NOT contain Python modules that shadow the 5 tools.

    Forbidden filename stems (case-insensitive) under ``hooks/lib/``:

    * ``defuddle*``
    * ``json_canvas*`` / ``jsoncanvas*``
    * ``obsidian_bases*`` / ``obsidianbases*``
    * ``obsidian_cli*`` / ``obsidiancli*``
    * ``obsidian_markdown*`` / ``obsidianmarkdown*``
    """
    hooks_lib = repo_root / "hooks" / "lib"
    forbidden_stems = (
        "defuddle",
        "json_canvas",
        "jsoncanvas",
        "obsidian_bases",
        "obsidianbases",
        "obsidian_cli",
        "obsidiancli",
        "obsidian_markdown",
        "obsidianmarkdown",
    )
    offenders: list[str] = []
    for path in sorted(hooks_lib.glob("*.py")):
        stem = path.stem.lower()
        if any(stem.startswith(stem_) for stem_ in forbidden_stems):
            offenders.append(str(path.relative_to(repo_root)))
    assert offenders == [], f"hub must not duplicate underlying tools; offenders: {offenders}"
    # Belt-and-suspenders: the facade module must also NOT have
    # imported any of the tool names into its globals().
    leaked = kepano_prose.forbidden_imports_present()
    assert leaked == (), f"hub globals leaked tool names: {leaked}"


def test_routes_emit_skill_invocation_block() -> None:
    """Each unique route emits an instruction text referencing the skill.

    The instruction must (a) name the underlying skill, (b) explicitly
    note that the hub does NOT duplicate the tool, and (c) include a
    sample trigger phrase. None of the instructions must execute the
    tool — we assert on the deterministic string shape only.
    """
    for phrase in (
        "把网页转成 Markdown",
        "Obsidian canvas",
        ".base",
        "obsidian 命令行",
        "Obsidian flavored markdown",
    ):
        match = kepano_prose.route_intent(phrase)
        assert match.skill is not None, f"unique match expected for {phrase!r}"
        assert match.instruction is not None
        assert match.diagnostic is None
        instruction = match.instruction
        assert "obsidian:" in instruction, instruction
        # The hub advertises that it does NOT duplicate the tool.
        assert "does not duplicate" in instruction or "not duplicate" in instruction


def test_ambiguous_input_prompts_user() -> None:
    # Phrase containing both "canvas" and "wikilink" tokens triggers
    # two routes (canvas + markdown).
    match = kepano_prose.route_intent("canvas with wikilink inside")

    assert match.skill is None
    assert match.diagnostic == kepano_prose.OSK_201
    assert match.instruction is not None
    assert "ambiguous" in match.instruction.lower()
    # Both candidate skills are listed in the prompt.
    assert "obsidian:json-canvas" in match.instruction
    assert "obsidian:obsidian-markdown" in match.instruction


def test_unknown_intent_falls_through_with_diagnostic() -> None:
    match = kepano_prose.route_intent("do something completely unrelated")

    assert match.routes == ()
    assert match.skill is None
    assert match.diagnostic == kepano_prose.OSK_202
    assert match.instruction is not None
    assert "unknown" in match.instruction.lower()
    # All five skills are listed so the operator can reformulate.
    for skill in (
        "obsidian:defuddle",
        "obsidian:json-canvas",
        "obsidian:obsidian-bases",
        "obsidian:obsidian-cli",
        "obsidian:obsidian-markdown",
    ):
        assert skill in match.instruction
