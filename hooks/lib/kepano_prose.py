r"""Machine-testable facade for the ``obsidian-suite:kepano-tools`` hub.

The hub is a **pure routing layer** over five installed
``obsidian:*`` skills (provided by the ``obsidian@obsidian-skills``
plugin). This module exposes:

* :data:`ROUTE_TABLE` — the routing matrix (kind → underlying skill).
* :func:`route_intent` — match a user phrase to a route; returns the
  underlying skill name plus a deterministic instruction string the
  hub surfaces to the operator.
* :func:`route_ambiguous` — when multiple routes match, prompt the
  operator with the candidate set.
* :func:`route_unknown` — when no route matches, fall through with a
  diagnostic explaining what was attempted.

Hard rules pinned by ``task-P11.2-brief.md``:

* No executable logic that overlaps with the five downstream tools.
  The hub never imports ``defuddle``, ``json_canvas``,
  ``obsidian_bases``, ``obsidian_cli``, or ``obsidian_markdown``.
* The hub produces an instruction text only — no Python import of the
  underlying tools, no execution of their internal helpers, no
  side effects.
* Ambiguous input prompts the user; unknown input falls through with
  a diagnostic.

Diagnostic codes owned by this layer:

* ``OSK-201`` — ambiguous intent (multiple routes match).
* ``OSK-202`` — unknown intent (no routes match).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

# ---------------------------------------------------------------------------
# Diagnostic codes owned by the kepano-tools prose facade
# ---------------------------------------------------------------------------

OSK_201: str = "OSK-201"  # ambiguous intent
OSK_202: str = "OSK-202"  # unknown intent

# ---------------------------------------------------------------------------
# Route table (routing matrix; one entry per kepano tool)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Route:
    """One row in the kepano-tools routing matrix.

    Attributes:
        kind:        short slug naming the route (``html`` /
                     ``canvas`` / ``bases`` / ``vault_cli`` /
                     ``markdown``).
        skill:       the underlying ``obsidian:*`` skill the hub routes to.
        sample:      a sample trigger phrase (verbatim from the SKILL.md
                     routing matrix so the prose + table stay in sync).
        keywords:    tuple of substrings; a user phrase matches this
                     route when ANY keyword appears as a case-insensitive
                     substring. Picked to mirror the trigger vocabulary
                     the SKILL.md documents.
    """

    kind: str
    skill: str
    sample: str
    keywords: tuple[str, ...]


ROUTE_TABLE: tuple[Route, ...] = (
    Route(
        kind="html",
        skill="obsidian:defuddle",
        sample="把网页转成 Markdown / 读网页 / 提取 HTML 内容",
        keywords=(
            "defuddle",
            "网页",
            "网页转",
            "提取 html",
            "extract html",
            "scrape",
            "html 内容",
            "html 转",
        ),
    ),
    Route(
        kind="canvas",
        skill="obsidian:json-canvas",
        sample="Obsidian canvas / .canvas / 画板 / 思维导图 / 流程图",
        keywords=(
            "json-canvas",
            "json canvas",
            ".canvas",
            "画板",
            "思维导图",
            "流程图",
            "canvas",
        ),
    ),
    Route(
        kind="bases",
        skill="obsidian:obsidian-bases",
        sample="Obsidian Bases / .base / 数据库视图 / 表格视图 / filter / formula",
        keywords=(
            "obsidian-bases",
            "obsidian bases",
            ".base",
            "bases",
            "数据库视图",
            "表格视图",
            "filter",
            "formula",
        ),
    ),
    Route(
        kind="vault_cli",
        skill="obsidian:obsidian-cli",
        sample="Obsidian CLI / obsidian 命令行 / 跑 obsidian 命令",
        keywords=(
            "obsidian-cli",
            "obsidian cli",
            "obsidian 命令",
            "命令行",
            "cli",
            "obsidian命令行",
        ),
    ),
    Route(
        kind="markdown",
        skill="obsidian:obsidian-markdown",
        sample="Obsidian flavored markdown / wikilink / callout / frontmatter",
        keywords=(
            "obsidian-markdown",
            "obsidian markdown",
            "obsidian-flavored markdown",
            "flavored markdown",
            "obsidian-flavored",
            "wikilink",
            "[[",
            "callout",
            "frontmatter",
            "obsidian 笔记",
            "obsidian 语法",
            "obsidian markdown 语法",
        ),
    ),
)


# ---------------------------------------------------------------------------
# Routing
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RouteMatch:
    """Result of routing a user phrase.

    Attributes:
        routes:      tuple of :class:`Route` matches. Empty when no
                     route matched (unknown intent); >1 when ambiguous.
        skill:       the underlying ``obsidian:*`` skill the operator
                     should be routed to. ``None`` when ``routes`` is
                     empty (unknown).
        instruction: deterministic instruction text the hub surfaces to
                     the operator; ``None`` when ``routes`` is empty.
        diagnostic:  ``OSK-201`` when ambiguous, ``OSK-202`` when
                     unknown, ``None`` when the match is unique.
    """

    routes: tuple[Route, ...]
    skill: str | None
    instruction: str | None
    diagnostic: str | None


def route_intent(phrase: str) -> RouteMatch:
    """Route a user phrase to one or more :class:`Route` matches.

    The match is case-insensitive substring over each route's
    :attr:`Route.keywords`. Whitespace is preserved.
    """
    if not isinstance(phrase, str) or not phrase:
        return RouteMatch(routes=(), skill=None, instruction=None, diagnostic=OSK_202)

    needle = phrase.casefold()
    matched = tuple(r for r in ROUTE_TABLE if any(k in needle for k in r.keywords))

    if not matched:
        return route_unknown(phrase)
    if len(matched) > 1:
        return route_ambiguous(phrase, matched)
    only = matched[0]
    return RouteMatch(
        routes=(only,),
        skill=only.skill,
        instruction=_invocation_instruction(only),
        diagnostic=None,
    )


def route_ambiguous(phrase: str, candidates: Iterable[Route]) -> RouteMatch:
    """Return an ambiguous-match result.

    The instruction lists the candidate skills so the operator can
    disambiguate. Diagnostic is ``OSK-201``.
    """
    cand_list = tuple(candidates)
    listed = ", ".join(f"`{c.skill}` ({c.kind})" for c in cand_list)
    body = (
        f"obsidian-suite:kepano-tools: ambiguous intent. The phrase {phrase!r} "
        f"matched {len(cand_list)} routes: {listed}. Please pick one."
    )
    return RouteMatch(
        routes=cand_list,
        skill=None,
        instruction=body,
        diagnostic=OSK_201,
    )


def route_unknown(phrase: str) -> RouteMatch:
    """Return an unknown-intent result.

    The instruction lists the available skills so the operator can
    reformulate. Diagnostic is ``OSK-202``.
    """
    listed = ", ".join(f"`{r.skill}` ({r.kind})" for r in ROUTE_TABLE)
    body = (
        f"obsidian-suite:kepano-tools: unknown intent. The phrase {phrase!r} "
        f"did not match any route. Available skills: {listed}."
    )
    return RouteMatch(
        routes=(),
        skill=None,
        instruction=body,
        diagnostic=OSK_202,
    )


def _invocation_instruction(route: Route) -> str:
    """Build the deterministic instruction text for a unique match."""
    return (
        f"obsidian-suite:kepano-tools: routing to `{route.skill}` "
        f"(kind: {route.kind}). Invoke the underlying skill — this hub "
        f"does not duplicate `{route.skill}`'s implementation. "
        f"Sample trigger phrase: {route.sample!r}."
    )


# ---------------------------------------------------------------------------
# No-implementation guard
# ---------------------------------------------------------------------------

#: Module names whose presence in this module's globals() indicates
#: the hub has accidentally shadowed one of the underlying tools.
#: Used by the ``test_no_duplicate_implementation_files`` scenario to
#: reject the implementation drift the SKILL.md explicitly bans.
_FORBIDDEN_IMPORTS: tuple[str, ...] = (
    "defuddle",
    "json_canvas",
    "obsidian_bases",
    "obsidian_cli",
    "obsidian_markdown",
)


def forbidden_imports_present() -> tuple[str, ...]:
    """Return the subset of :data:`_FORBIDDEN_IMPORTS` present in this module.

    The function inspects :func:`globals` so it can detect both ``import
    obsidian_markdown`` and ``from obsidian_markdown import ...`` shapes,
    as well as accidental attribute assignment. The test suite asserts
    the tuple is empty.
    """
    g = globals()
    return tuple(name for name in _FORBIDDEN_IMPORTS if name in g)


__all__ = [
    "OSK_201",
    "OSK_202",
    "ROUTE_TABLE",
    "Route",
    "RouteMatch",
    "forbidden_imports_present",
    "route_ambiguous",
    "route_intent",
    "route_unknown",
]
