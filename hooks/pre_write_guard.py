#!/usr/bin/env python3
r"""obsidian-suite strict PreToolUse guard (P5).

Replaces the legacy ``hooks/pre-write-guard.py``. The new script is a
single entry point covering both ``Write`` and ``Edit``; it reads
stdin JSON, classifies the target path, and either:

* **echoes stdin unchanged** (allow), or
* **emits a structured ``hookSpecificOutput`` JSON** with a deny
  decision and a diagnostic code in the ``OSW-4xx`` family.

Hard rules pinned by the brief:

* The matcher in ``hooks/hooks.json`` is ``Write|Edit``; this script
  is the only one invoked for both. The diagnostic surface
  distinguishes the two via :func:`_diagnostic_for_op`.
* For formal-note and artifact create writes, a valid CREATE ticket
  is required (``OSW-301`` if absent; ``OSW-102..OSW-106`` if the
  presented ticket fails one of the validation steps; ``OSW-106`` if
  the ticket's kind does not match the target's classification).
* For updates (Edit), an UPDATE ticket bound to both the current
  file's ``source_sha256`` AND the patch payload's ``patch_sha256``
  is required. The hook reads the current file, recomputes the two
  hashes, and rejects with ``OSW-401`` (source changed) or
  ``OSW-402`` (patch mismatch) on any drift.
* Body-only ``okm:`` detection (``OSW-004``) fires on Write before
  the ticket is consumed, so a vault write that LOOKS fine but has
  an ``okm:`` line in the body is still denied.
* Path traversal / symlink escape (``OSW-302``) is detected by
  checking whether the canonical path is inside the configured
  vault root AND whether the original path contained a ``..``
  segment that looked like an attempted escape.
* Unable to determine containment for a probable vault write
  (``OSW-303``) fails closed with exit 2.
* Hook error during a probable vault write fails closed (exit 2);
  on a confirmed non-vault path, an exception degrades to exit 0
  with stdin echoed (the legacy contract).
* ``OBSIDIAN_BYPASS_SKILL=1`` is the only bypass; when set, the
  hook echoes stdin unchanged.

Configuration (env vars, set by ``hooks/hooks.json`` or the
operator):

* ``OBSIDIAN_VAULT_ROOT`` — absolute path to the Obsidian vault.
  Defaults to the legacy ``D:\\ObsidianWorkSpace\\workspace`` on
  Windows for backwards compatibility with the prior hook; tests
  override this via the env they pass to ``subprocess.run``.
* ``OBSIDIAN_TICKET_STATE`` — directory containing ``{id}.json``
  ticket files. Defaults to ``<plugin>/state/tickets/`` via the
  ticket store's lazy default.
* ``OBSIDIAN_BYPASS_SKILL`` — ``"1"`` to bypass; ignored otherwise.

Diagnostic output format (structured JSON to stdout):

.. code-block:: json

    {
      "hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": "<actionable message>",
        "diagnostic": {
          "code": "OSW-301",
          "vault_relative": "00-Inbox/unprocessed/x.md",
          "short_hash_prefix": "ab12"
        }
      }
    }
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any, Final

# Hook entry points import from ``hooks.lib.*``; the plugin is
# installed editable so this works regardless of CWD.
from hooks.lib.canonical_path import (
    CanonicalPath,
    VaultCategory,
    configure_vault_root,
    is_within,
    normalize,
)
from hooks.lib.frontmatter import FrontmatterError, parse_leading_frontmatter
from hooks.lib.ticket_store import (
    TicketError,
    TicketRequest,
)
from hooks.lib.ticket_store import (
    configure as configure_ticket_store,
)
from hooks.lib.ticket_store import (
    consume as ticket_consume,
)
from hooks.lib.ticket_store import (
    peek as ticket_peek,
)

# ---------------------------------------------------------------------------
# Diagnostic codes owned by this script
# ---------------------------------------------------------------------------

OSW_004: Final = "OSW-004"  # body-only okm: (frontmatter)
OSW_102: Final = "OSW-102"  # ticket expired (ticket_store)
OSW_103: Final = "OSW-103"  # ticket consumed (ticket_store)
OSW_104: Final = "OSW-104"  # ticket path mismatch (ticket_store)
OSW_105: Final = "OSW-105"  # ticket hash mismatch (ticket_store)
OSW_106: Final = "OSW-106"  # ticket kind mismatch (ticket_store)
OSW_301: Final = "OSW-301"  # vault formal/artifact write without a ticket
OSW_302: Final = "OSW-302"  # path traversal / symlink escape
OSW_303: Final = "OSW-303"  # unable to determine containment (fail closed)
OSW_401: Final = "OSW-401"  # source file changed (source_sha256 mismatch)
OSW_402: Final = "OSW-402"  # patch payload mismatch (patch_sha256 mismatch)

#: Map from ticket-store diagnostic codes to this hook's surface.
#: The hook never invents its own codes for ticket failures — it
#: reports whatever the ticket store returned. The mapping exists
#: only to document the contract in one place.
_TICKET_ERROR_CODES: Final[frozenset[str]] = frozenset(
    {"OSW-101", "OSW-102", "OSW-103", "OSW-104", "OSW-105", "OSW-106", "OSW-107"}
)

# ---------------------------------------------------------------------------
# Environment knobs
# ---------------------------------------------------------------------------

ENV_VAULT_ROOT: Final = "OBSIDIAN_VAULT_ROOT"
ENV_TICKET_STATE: Final = "OBSIDIAN_TICKET_STATE"
ENV_BYPASS: Final = "OBSIDIAN_BYPASS_SKILL"

#: Legacy default vault root for Windows — kept for compatibility
#: with the prior hook; the env var always wins when set.
_LEGACY_VAULT_ROOT: Final[str] = "D:\\ObsidianWorkSpace\\workspace"


# ---------------------------------------------------------------------------
# Configuration bootstrap
# ---------------------------------------------------------------------------


def _configure_modules() -> tuple[Path | None, Path | None]:
    """Configure :mod:`hooks.lib.canonical_path` and ticket store from env.

    Returns ``(vault_root, ticket_state)`` as :class:`pathlib.Path` or
    ``None`` if the env var is not set. The canonical-path module
    silently no-ops when no vault root is configured; the ticket store
    lazily defaults to ``<plugin>/state/tickets/`` so it works even
    without the env var.
    """
    vault_str = os.environ.get(ENV_VAULT_ROOT)
    ticket_str = os.environ.get(ENV_TICKET_STATE)
    vault = Path(vault_str) if vault_str else None
    ticket_state = Path(ticket_str) if ticket_str else None
    if vault is not None:
        try:
            configure_vault_root(vault)
        except (TypeError, ValueError):
            vault = None
    if ticket_state is not None:
        try:
            configure_ticket_store(ticket_state)
        except TypeError:
            ticket_state = None
    return vault, ticket_state


# ---------------------------------------------------------------------------
# Diagnostic payload construction
# ---------------------------------------------------------------------------


def _deny_payload(
    reason: str,
    *,
    code: str,
    vault_relative: str | None = None,
    short_hash: str | None = None,
) -> dict[str, Any]:
    """Build the structured ``hookSpecificOutput`` JSON for a deny."""
    diagnostic: dict[str, Any] = {"code": code}
    if vault_relative is not None:
        diagnostic["vault_relative"] = vault_relative
    if short_hash is not None:
        diagnostic["short_hash_prefix"] = short_hash
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
            "diagnostic": diagnostic,
        }
    }


def _vault_relative(canonical: CanonicalPath, vault: Path) -> str:
    """Render a vault-relative POSIX path for the diagnostic payload.

    The brief expects the ``vault_relative`` field to be a
    forward-slashed path relative to the vault root. We build it
    from the canonical form by stripping the vault root prefix.
    """
    canonical_root = normalize(str(vault)).canonical.rstrip("/")
    if canonical.canonical.startswith(canonical_root + "/"):
        return canonical.canonical[len(canonical_root) + 1 :]
    return canonical.canonical


# ---------------------------------------------------------------------------
# Path classification
# ---------------------------------------------------------------------------


def _is_probable_vault_write(raw_path: str) -> bool:
    """Heuristic: is this raw text "likely destined for the vault"?

    Used to decide whether a malformed-stdin deny falls closed
    (OSW-303) or falls open (echo stdin). The legacy hook used
    substring markers like ``ObsidianWorkSpace`` + ``/workspace/``
    + ``.md``; we keep that lightweight heuristic and additionally
    allow the configured vault root as a substring.

    Path separators are normalized to forward slashes before
    comparison so the check is consistent on Windows (env vars
    are typically back-slashed) regardless of how the raw text
    is formatted.
    """
    if not raw_path:
        return False
    lowered = raw_path.lower()
    if "obsidianworkspace" in lowered:
        return True
    if "obsidian_test_vault" in lowered:
        return True
    if "/workspace/" in lowered or "\\workspace\\" in lowered:
        return True
    # The configured vault root (forward-slashed) appears
    # anywhere in the raw text. Substring (not startswith) so a
    # malformed JSON like ``{... the path might be: <vault>...``
    # is still detected. Compare forward-slashed forms on both
    # sides so Windows backslashes don't break the match.
    vault_str = os.environ.get(ENV_VAULT_ROOT)
    if vault_str:
        vault_fwd = vault_str.replace("\\", "/").lower()
        if vault_fwd in lowered:
            return True
    return False


def _classify_path(
    raw_path: str,
) -> tuple[VaultCategory, CanonicalPath, bool]:
    """Classify ``raw_path`` and report whether traversal was attempted.

    Returns ``(category, canonical, traversal_attempted)``. The
    third element is True when the original path contained a
    ``..`` segment that, after canonicalization, took the path
    outside the configured vault. That is the OSW-302 case.

    Containment failures from :func:`is_within` are deliberately
    propagated to :func:`main`, which fails closed with ``OSW-303``
    when ``raw_path`` is a probable vault target and fails open only
    for a confirmed non-vault operation.
    """
    canonical = normalize(raw_path)
    raw_has_traversal = ".." in Path(raw_path.replace("\\", "/")).parts
    is_inside = is_within(canonical, _vault_root_canonical())
    if not is_inside and raw_has_traversal:
        # Path was attempted from a vault-shaped prefix but
        # canonicalized outside the vault root. This is the
        # OSW-302 signature.
        return VaultCategory.NON_VAULT, canonical, True
    if not is_inside:
        return VaultCategory.NON_VAULT, canonical, False
    # Inside the vault — bucket by directory and filename.
    from hooks.lib.canonical_path import classify  # local import to avoid cycles

    return classify(canonical), canonical, False


def _vault_root_canonical() -> CanonicalPath:
    """Return the configured vault root as a :class:`CanonicalPath`.

    The canonical-path module exposes the configured root only as
    an internal; we read it from the module attribute. If no vault
    root is configured, we return a sentinel outside every real
    path so containment checks return False.
    """
    from hooks.lib import canonical_path as _cp

    root = _cp._VAULT_ROOT  # type: ignore[attr-defined]
    if root is None:
        return normalize("__no_vault_configured__")
    return root


# ---------------------------------------------------------------------------
# Hashing helpers (mirror the writer)
# ---------------------------------------------------------------------------


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _patch_sha256(old: str, new: str) -> str:
    return _sha256(f"{old}\x00{new}")


# ---------------------------------------------------------------------------
# Stdin parsing
# ---------------------------------------------------------------------------


def _load_stdin() -> dict[str, Any] | None:
    """Read stdin and parse it as JSON; return None on parse failure."""
    raw = sys.stdin.read()
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return data


def _tool_input(data: dict[str, Any]) -> dict[str, Any]:
    """Return ``data['tool_input']`` or an empty dict."""
    out = data.get("tool_input")
    return out if isinstance(out, dict) else {}


def _ticket_id(data: dict[str, Any]) -> str | None:
    """Return the presented ticket id from the obsidian_suite envelope."""
    env = data.get("obsidian_suite")
    if not isinstance(env, dict):
        return None
    ticket_id = env.get("ticket_id")
    return ticket_id if isinstance(ticket_id, str) and ticket_id else None


def _presented_hashes(data: dict[str, Any]) -> dict[str, str | None]:
    """Return the caller-presented hash triple (content/source/patch)."""
    env = data.get("obsidian_suite")
    if not isinstance(env, dict):
        return {"content": None, "source": None, "patch": None}
    return {
        "content": env.get("presented_sha256"),
        "source": env.get("presented_source_sha256"),
        "patch": env.get("presented_patch_sha256"),
    }


# ---------------------------------------------------------------------------
# Write / Edit handlers
# ---------------------------------------------------------------------------


def _handle_write(
    tool_input: dict[str, Any],
    file_path: str,
    canonical: CanonicalPath,
    category: VaultCategory,
    vault: Path | None,
) -> dict[str, Any] | None:
    """Validate a Write tool call. Return a deny payload or None to allow.

    Order of checks (each step may yield a deny):

    1. Body-only ``okm:`` — only meaningful for Write (Edit has no
       full content). The frontmatter parser raises ``OSW-004``
       directly when the body contains a top-level ``okm:`` line.
    2. ``.obsidian`` internal — allowed, no payload.
    3. Artifact / formal / outside-vault — handled by category
       elsewhere; here we only deal with ``VAULT_FORMAL`` and
       ``VAULT_ARTIFACT``.
    4. Vault write requires a ticket. If absent → ``OSW-301``.
       If present but invalid → ``OSW-1xx`` (from ticket store).
    5. If a valid ticket is found, the ticket is NOT consumed here
       — the writer does that on the success path. The hook only
       *checks* the ticket.
    """
    content = tool_input.get("content")
    if not isinstance(content, str):
        # No content is suspicious for a Write but is not a
        # diagnostic in its own right. We allow it to fall through
        # to the ticket check; the writer's schema will reject
        # the empty content if needed.
        content = ""

    # 1. Body-only okm: detection. parse_leading_frontmatter
    #    returns a dict when the leading block parses cleanly and
    #    raises FrontmatterError(OSW-004) when a body okm: line
    #    is present. We only run this on a vault write so the
    #    false-positive cost is paid only when it matters.
    if category in (VaultCategory.VAULT_FORMAL, VaultCategory.VAULT_ARTIFACT):
        try:
            parse_leading_frontmatter(content)
        except FrontmatterError as exc:
            if exc.code == OSW_004:
                rel = _vault_relative(canonical, vault) if vault else None
                return _deny_payload(
                    "okm: detected in body (outside leading frontmatter "
                    "block); this is not metadata. Rewrite the file using "
                    "obsidian-suite:writing, which renders a clean leading "
                    "block and embeds okm there.",
                    code=OSW_004,
                    vault_relative=rel,
                )
            # Any other frontmatter error is a malformed note
            # block — surface as OSW-301 with the frontmatter code
            # in the reason so the writer can fix it.
            rel = _vault_relative(canonical, vault) if vault else None
            return _deny_payload(
                f"frontmatter error ({exc.code}): {exc}. Rewrite via "
                "obsidian-suite:writing for a clean block.",
                code=exc.code,
                vault_relative=rel,
            )

    # 2. The category was already determined upstream; the caller
    #    routes .obsidian and non-vault before reaching us. We
    #    still defensively check just in case.
    if category == VaultCategory.VAULT_INTERNAL:
        return None
    if category == VaultCategory.NON_VAULT:
        return None

    # 3. Vault write — must have a ticket.
    return _validate_create_ticket(
        content=content,
        canonical=canonical,
        category=category,
        vault=vault,
        data_for_ticket_id=_caller_envelope(),
        presented_sha=tool_input.get("content_sha256"),
    )


def _handle_edit(
    tool_input: dict[str, Any],
    file_path: str,
    canonical: CanonicalPath,
    category: VaultCategory,
    vault: Path | None,
) -> dict[str, Any] | None:
    """Validate an Edit tool call. Return a deny payload or None to allow."""
    if category in (VaultCategory.NON_VAULT, VaultCategory.VAULT_INTERNAL):
        return None
    old_string = tool_input.get("old_string")
    new_string = tool_input.get("new_string")
    if not isinstance(old_string, str) or not isinstance(new_string, str):
        rel = _vault_relative(canonical, vault) if vault else None
        return _deny_payload(
            "Edit payload missing old_string or new_string.",
            code=OSW_301,
            vault_relative=rel,
        )
    # Read the current source file. If it does not exist, that
    # is a source-not-found error → treat as a no-ticket situation
    # (the writer would raise OSW-206 separately on the success
    # path; here we deny the unsafe operation).
    abs_path = Path(file_path)
    if not abs_path.exists():
        rel = _vault_relative(canonical, vault) if vault else None
        return _deny_payload(
            f"source file does not exist at {file_path}; cannot compute "
            "source_sha256 for an update ticket.",
            code=OSW_301,
            vault_relative=rel,
        )
    source_text = abs_path.read_text(encoding="utf-8")
    source_sha = _sha256(source_text)
    patch_sha = _patch_sha256(old_string, new_string)

    # The hook MUST look up the ticket BEFORE consuming, so it can
    # distinguish source-file drift (OSW-401) from patch-payload
    # drift (OSW-402). ticket_consume would surface any mismatch
    # as OSW-105, which loses the diagnostic context the brief
    # requires.
    ticket_id = _ticket_id(_caller_envelope())
    rel = _vault_relative(canonical, vault) if vault else None
    if not ticket_id:
        return _deny_payload(
            "vault edit without a ticket. Use the writer's update path "
            "(obsidian-suite:writing or the lifecycle/link skills) to "
            "issue a one-time update ticket bound to the current source "
            "and the exact old/new patch payload.",
            code=OSW_301,
            vault_relative=rel,
        )
    try:
        issued = ticket_peek(ticket_id)
    except TicketError as exc:
        # OSW-101 (missing), OSW-102 (expired), OSW-103 (consumed),
        # OSW-107 (malformed) — pass through verbatim.
        return _deny_payload(
            f"ticket {ticket_id!r} rejected ({exc.code}): {exc}",
            code=exc.code,
            vault_relative=rel,
        )

    # Compare the hook-recomputed hashes against the ticket's stored
    # hashes. The brief is explicit: source drift is OSW-401,
    # patch drift is OSW-402.
    #
    # SECURITY: a CREATE ticket stores ``source_sha256=None`` and
    # ``patch_sha256=None``; the legacy ``is not None`` guards
    # silently passed that case and the UPDATE consume then
    # succeeded because ``_validate_hashes`` only checks source/patch
    # when the issued operation is ``"update"``. As a defense in
    # depth we (a) require the issued operation to be ``"update"``,
    # and (b) tighten the two ``is not None`` guards to direct
    # ``!=`` comparisons so a None issued value vs a real recomputed
    # value is rejected as drift rather than silently accepted.
    if issued.operation != "update":
        return _deny_payload(
            f"ticket {ticket_id!r} was issued for {issued.operation!r} "
            "but the hook is processing an Edit. Re-issue the ticket via "
            "the writer's update path (obsidian-suite:writing or "
            "lifecycle/link skills) so source_sha256 and patch_sha256 "
            "are bound to the current source and the exact old/new "
            "patch payload.",
            code=OSW_106,
            vault_relative=rel,
        )
    if issued.source_sha256 != source_sha:
        return _deny_payload(
            "source file has changed since the ticket was issued "
            f"(file_sha={source_sha[:12]}, ticket_sha={issued.source_sha256[:12]}); "
            "re-read the file and re-issue the ticket.",
            code=OSW_401,
            vault_relative=rel,
            short_hash=source_sha[:4],
        )
    if issued.patch_sha256 != patch_sha:
        return _deny_payload(
            "Edit patch payload does not match the ticket's "
            f"patch_sha256 (patch={patch_sha[:12]}, "
            f"ticket_patch={issued.patch_sha256[:12]}); the writer must "
            "reissue a ticket for the exact old/new pair.",
            code=OSW_402,
            vault_relative=rel,
            short_hash=patch_sha[:4],
        )

    # All hash checks pass; now consume the ticket for the bookkeeping
    # pass. The ticket is consumed AFTER the hash checks, so OSW-401
    # / OSW-402 wins over the consume-time errors.
    return _consume_update_ticket(
        ticket_id=ticket_id,
        canonical=canonical,
        kind=_ticket_kind(category),
        source_sha=source_sha,
        patch_sha=patch_sha,
        rel=rel,
    )


# ---------------------------------------------------------------------------
# Ticket validation (consume the presented ticket)
# ---------------------------------------------------------------------------


#: Module-level envelope so _handle_write / _handle_edit can read
#: the presented ticket_id and hashes without re-passing the
#: payload through the call stack. Set by main() before any
#: handler runs.
_CALLER_ENVELOPE: dict[str, Any] = {}


def _caller_envelope() -> dict[str, Any]:
    return _CALLER_ENVELOPE


def _ticket_kind(category: VaultCategory) -> str:
    """Map a path category to the ticket kind that the writer would issue."""
    if category == VaultCategory.VAULT_ARTIFACT:
        return "artifact"
    return "formal"


def _validate_create_ticket(
    *,
    content: str,
    canonical: CanonicalPath,
    category: VaultCategory,
    vault: Path | None,
    data_for_ticket_id: dict[str, Any],
    presented_sha: str | None = None,
) -> dict[str, Any] | None:
    """Validate the create ticket presented alongside a Write.

    The brief requires the hook to bind the write to the ticket's
    ``content_sha256``. The presented ``presented_sha256`` in the
    ``obsidian_suite`` envelope is the caller's snapshot of the
    content hash; the hook uses it (when present) so a stale
    snapshot surfaces as ``OSW-105`` from the ticket store. When
    the caller did not provide a presented sha (the writer
    path), the hook falls back to the recomputed sha256 of the
    content in the Write payload.
    """
    ticket_id = _ticket_id(data_for_ticket_id)
    rel = _vault_relative(canonical, vault) if vault else None
    if not ticket_id:
        return _deny_payload(
            "vault write without a ticket. Use obsidian-suite:writing to "
            "render the content and issue a one-time ticket; then re-write "
            "the file with the same ticket id in obsidian_suite.ticket_id.",
            code=OSW_301,
            vault_relative=rel,
        )
    # Peek the ticket first so OSW-101/102/103/107 surface
    # BEFORE we touch content. The actual consume still happens
    # at the end so the ticket is retired exactly once.
    try:
        ticket_peek(ticket_id)
    except TicketError as exc:
        return _deny_payload(
            f"ticket {ticket_id!r} rejected ({exc.code}): {exc}",
            code=exc.code,
            vault_relative=rel,
        )

    presented = _presented_hashes(data_for_ticket_id)
    kind = _ticket_kind(category)
    # SECURITY: the hook MUST independently hash the actual Write
    # payload (the bytes that will land on disk) and compare that
    # against any presented_sha256 in the envelope. Trusting
    # presented_sha256 alone allowed an attacker to snapshot a
    # harmless hash, mutate tool_input.content after the ticket was
    # issued, and still pass the consume path because the ticket
    # and envelope agreed on a value that no longer reflected the
    # real bytes. See task-P5.3-brief.md §"OSW-105 content drift".
    recomputed_sha: str | None = _sha256(content) if content else None
    presented_content_sha: str | None = str(presented["content"]) if presented["content"] else None
    if presented_content_sha is not None:
        if recomputed_sha != presented_content_sha:
            short = recomputed_sha[:4] if recomputed_sha is not None else "none"
            return _deny_payload(
                "Write content sha256 drift between the ticket snapshot "
                "(presented_sha256) and the actual tool_input.content. "
                "Re-issue the ticket against the current Write payload "
                "or remove the presented_sha256 from the envelope.",
                code=OSW_105,
                vault_relative=rel,
                short_hash=short,
            )
        content_sha: str | None = recomputed_sha
    elif content:
        content_sha = recomputed_sha
    else:
        content_sha = None
    req = TicketRequest(
        canonical_target=canonical,
        operation="create",
        content_sha256=content_sha,
        source_sha256=None,
        patch_sha256=None,
        kind=kind,  # type: ignore[arg-type]
    )
    return _consume_or_translate(
        ticket_id=ticket_id,
        req=req,
        rel=rel,
    )


def _consume_update_ticket(
    *,
    ticket_id: str,
    canonical: CanonicalPath,
    kind: str,
    source_sha: str,
    patch_sha: str,
    rel: str | None,
) -> dict[str, Any] | None:
    """Consume the update ticket after the hash checks in :func:`_handle_edit`.

    The hash checks in :func:`_handle_edit` already validated
    OSW-401 (source drift) and OSW-402 (patch drift) explicitly;
    this consume call only books the one-time-use of the ticket.
    """
    req = TicketRequest(
        canonical_target=canonical,
        operation="update",
        content_sha256=None,
        source_sha256=source_sha,
        patch_sha256=patch_sha,
        kind=kind,  # type: ignore[arg-type]
    )
    return _consume_or_translate(ticket_id=ticket_id, req=req, rel=rel)


def _consume_or_translate(
    *,
    ticket_id: str,
    req: TicketRequest,
    rel: str | None,
) -> dict[str, Any] | None:
    """Consume the presented ticket; translate ticket-store errors to denies."""
    try:
        ticket_consume(ticket_id, req)
    except TicketError as exc:
        # Map ticket-store codes to hook-surface codes. They are
        # already in the OSW-1xx range so the caller's pattern
        # match works either way; we pass through verbatim.
        return _deny_payload(
            f"ticket {ticket_id!r} rejected ({exc.code}): {exc}",
            code=exc.code,
            vault_relative=rel,
        )
    return None  # ticket consumed; allow


# ---------------------------------------------------------------------------
# Hook entry point
# ---------------------------------------------------------------------------


def main() -> int:
    """Single entry point invoked by Claude Code's PreToolUse hook.

    Exit codes:

    * ``0`` — allow (or echo-stdin's stdin on a confirmed non-vault
      malformed input).
    * ``2`` — deny with fail-closed semantics (used when the hook
      itself errored on a probable vault write).
    """
    global _CALLER_ENVELOPE

    # 0. Bypass switch.
    if os.environ.get(ENV_BYPASS) == "1":
        sys.stdout.write(sys.stdin.read())
        return 0

    raw_stdin = sys.stdin.read()
    try:
        data = json.loads(raw_stdin)
    except (json.JSONDecodeError, ValueError):
        # Malformed input. Decide allow vs fail-closed by the
        # probable-vault heuristic on the raw bytes.
        if _is_probable_vault_write(raw_stdin):
            sys.stdout.write(
                json.dumps(
                    _deny_payload(
                        "stdin was not valid JSON but the raw text looks "
                        "like a vault write; refusing to fail open. Inspect "
                        "the tool input and re-issue.",
                        code=OSW_303,
                    )
                )
            )
            return 2
        sys.stdout.write(raw_stdin)
        return 0
    if not isinstance(data, dict):
        if _is_probable_vault_write(raw_stdin):
            sys.stdout.write(
                json.dumps(
                    _deny_payload(
                        "stdin was not a JSON object but the raw text looks "
                        "like a vault write; refusing to fail open.",
                        code=OSW_303,
                    )
                )
            )
            return 2
        sys.stdout.write(raw_stdin)
        return 0

    _CALLER_ENVELOPE = data

    # Configure modules from env. We do this AFTER parsing stdin
    # so a malformed input can still be evaluated against the
    # probable-vault heuristic above.
    vault, _ticket_state = _configure_modules()

    tool_input = _tool_input(data)
    file_path = tool_input.get("file_path") or tool_input.get("path") or ""
    tool_name = data.get("tool_name") or ""

    try:
        category, canonical, traversal = _classify_path(str(file_path))
    except Exception:
        if _is_probable_vault_write(str(file_path)):
            sys.stdout.write(
                json.dumps(
                    _deny_payload(
                        f"unable to determine containment for {file_path!r}; "
                        "failing closed because the path looks like a vault write.",
                        code=OSW_303,
                    )
                )
            )
            return 2
        sys.stdout.write(raw_stdin)
        return 0

    # Path traversal: outside the vault, but the raw path had
    # ``..`` segments. This is the OSW-302 signature.
    if traversal:
        sys.stdout.write(
            json.dumps(
                _deny_payload(
                    f"path {file_path!r} contains traversal segments that "
                    "escape the configured vault root; refusing.",
                    code=OSW_302,
                )
            )
        )
        return 0

    # Non-vault and .obsidian are always allowed.
    if category in (VaultCategory.NON_VAULT, VaultCategory.VAULT_INTERNAL):
        sys.stdout.write(raw_stdin)
        return 0

    # Vault formal/artifact — dispatch by tool name.
    try:
        if tool_name == "Edit":
            deny = _handle_edit(tool_input, str(file_path), canonical, category, vault)
        else:
            # Default: treat as Write. The hook command's matcher
            # in hooks.json only routes Write|Edit, so anything
            # else reaching this point is operator error.
            deny = _handle_write(tool_input, str(file_path), canonical, category, vault)
    except Exception as exc:  # defensive: never fail open on vault writes
        rel = _vault_relative(canonical, vault) if vault else None
        sys.stdout.write(
            json.dumps(
                _deny_payload(
                    f"hook error: {type(exc).__name__}: {exc}; "
                    "failing closed because the path is a vault write.",
                    code=OSW_303,
                    vault_relative=rel,
                )
            )
        )
        return 2

    if deny is None:
        sys.stdout.write(raw_stdin)
        return 0
    sys.stdout.write(json.dumps(deny))
    return 0


if __name__ == "__main__":
    sys.exit(main())
