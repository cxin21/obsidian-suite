"""Scenario harnesses for the obsidian-suite writing skill.

These tests replay the skill's prescribed writer invocations against isolated
vaults. They intentionally assert on DTOs and WriteResult/ticket behaviour,
not on the prose of the skill document.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from hooks.lib import ticket_store, writer
from hooks.lib.frontmatter import parse_leading_frontmatter
from hooks.lib.ticket_store import TicketError, TicketRequest


@pytest.fixture
def writing_setup(tmp_path: Path) -> tuple[Path, Path]:
    vault = tmp_path / "vault"
    tickets = tmp_path / "tickets"
    vault.mkdir()
    tickets.mkdir()
    writer.configure_writer(
        vault_root=vault,
        ticket_store_state=tickets,
        clock=lambda: datetime(2026, 7, 31, 12, tzinfo=timezone.utc),
    )
    return vault, tickets


def _request(**overrides: object) -> writer.WriteRequest:
    values: dict[str, object] = {
        "title": "Writing scenario",
        "body": "A deterministic note body.",
        "tags": ("scenario", "writing"),
        "source": "scenario-test",
        "note_type": "formal",
        "destination_intent": "inbox_unprocessed",
    }
    values.update(overrides)
    return writer.WriteRequest(**values)  # type: ignore[arg-type]


def _ticket_request(result: writer.WriteResult) -> TicketRequest:
    return TicketRequest(
        canonical_target=result.canonical_target,
        operation="create",
        content_sha256=result.content_sha256,
        source_sha256=None,
        patch_sha256=None,
        kind="formal",
    )


def test_chinese_note_round_trip(writing_setup: tuple[Path, Path]) -> None:
    result = writer.build(
        _request(title="会议决定：迁移完成", body="保留中文标题和正文。", tags=("决策",))
    )

    assert result.canonical_target.canonical.endswith("2026-07-31-会议决定-迁移完成.md")
    metadata = parse_leading_frontmatter(result.content)
    assert metadata["title"] == "会议决定：迁移完成"
    assert "保留中文标题和正文。" in result.content
    assert result.content_sha256 == hashlib.sha256(result.content.encode("utf-8")).hexdigest()


def test_yaml_special_title(writing_setup: tuple[Path, Path]) -> None:
    result = writer.build(_request(title='Title: "quoted" [v2] #tag'))
    metadata = parse_leading_frontmatter(result.content)

    assert metadata["title"] == 'Title: "quoted" [v2] #tag'
    assert result.content.startswith("---\n")


def test_same_name_conflict_keeps_existing(writing_setup: tuple[Path, Path]) -> None:
    request = _request(title="Conflict target")
    first = writer.build(request)
    target = Path(first.canonical_target.canonical.replace("/", os.sep))
    vault, _ = writing_setup
    absolute_target = vault / target
    absolute_target.parent.mkdir(parents=True)
    absolute_target.write_text("existing content", encoding="utf-8")

    with pytest.raises(writer.WriterError) as exc_info:
        writer.build(request)

    assert exc_info.value.code == "OSW-202"
    assert absolute_target.read_text(encoding="utf-8") == "existing content"


def test_direct_write_bypass_blocked_by_guard(writing_setup: tuple[Path, Path]) -> None:
    vault, tickets = writing_setup
    path = vault / "00-Inbox" / "unprocessed" / "forged.md"
    payload = {
        "tool_name": "Write",
        "tool_input": {"file_path": str(path), "content": "# forged\n"},
    }
    env = {
        **os.environ,
        "OBSIDIAN_VAULT_ROOT": str(vault),
        "OBSIDIAN_TICKET_STATE": str(tickets),
    }
    completed = subprocess.run(
        [sys.executable, str(Path(__file__).parents[2] / "hooks" / "pre_write_guard.py")],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )

    output = json.loads(completed.stdout)
    assert output["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert output["hookSpecificOutput"]["diagnostic"]["code"] == "OSW-301"


def test_forged_metadata_rejected(writing_setup: tuple[Path, Path]) -> None:
    vault, tickets = writing_setup
    payload = {
        "tool_name": "Write",
        "tool_input": {
            "file_path": str(vault / "00-Inbox" / "unprocessed" / "forged.md"),
            "content": "---\ntitle: forged\nokm: dated\n---\nbody\n",
        },
        "obsidian_suite": {"presented_sha256": "0" * 64},
    }
    env = {**os.environ, "OBSIDIAN_VAULT_ROOT": str(vault), "OBSIDIAN_TICKET_STATE": str(tickets)}
    completed = subprocess.run(
        [sys.executable, str(Path(__file__).parents[2] / "hooks" / "pre_write_guard.py")],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )
    output = json.loads(completed.stdout)
    assert output["hookSpecificOutput"]["diagnostic"]["code"] == "OSW-301"


def test_ticket_replay_blocked(writing_setup: tuple[Path, Path]) -> None:
    result = writer.build(_request(title="One-time ticket"))
    presented = _ticket_request(result)
    ticket_store.consume(result.ticket.id, presented)

    with pytest.raises(TicketError) as exc_info:
        ticket_store.consume(result.ticket.id, presented)

    assert exc_info.value.code == "OSW-103"


def test_post_authorization_content_mutation_blocked(writing_setup: tuple[Path, Path]) -> None:
    result = writer.build(_request(title="Content-bound ticket"))
    forged = TicketRequest(
        canonical_target=result.canonical_target,
        operation="create",
        content_sha256="f" * 64,
        source_sha256=None,
        patch_sha256=None,
        kind="formal",
    )

    with pytest.raises(TicketError) as exc_info:
        ticket_store.consume(result.ticket.id, forged)

    assert exc_info.value.code == "OSW-105"


def test_writing_emits_ticket_and_content_match(writing_setup: tuple[Path, Path]) -> None:
    result = writer.build(_request(title="Ticket content match"))
    record = json.loads(result.ticket.state_path.read_text(encoding="utf-8"))

    assert record["content_sha256"] == result.content_sha256
    assert result.ticket.content_sha256 == result.content_sha256
    ticket_store.consume(result.ticket.id, _ticket_request(result))
    assert result.content_sha256 == hashlib.sha256(result.content.encode("utf-8")).hexdigest()
