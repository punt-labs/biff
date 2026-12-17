"""A context that changes keeps the talk state a conversation lives in."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

import pytest

from biff.daemon.operations.cli_context import CliContext
from biff.nats_relay import NatsRelay
from biff.relay import LocalRelay
from biff.wire.models import BiffConfig
from biff.wire.talk_types import TalkPhase

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def ctx(tmp_path: Path) -> CliContext:
    context = CliContext(
        relay=LocalRelay(tmp_path),
        config=BiffConfig(user="kai", repo_name="test"),
        session_key="kai:abc12345",
        user="kai",
        tty="abc12345",
        tty_name="tty1",
    )
    context.talk.begin_invite(
        partner="eric", partner_tty="tty2", partner_key="eric:def67890"
    )
    return context


def test_new_org_repos_keep_the_conversation(ctx: CliContext) -> None:
    changed = ctx.with_org_repos(frozenset({"acme-api"}))
    assert (changed.org_repos, changed.talk.phase) == (
        frozenset({"acme-api"}),
        TalkPhase.INVITING,
    )


def test_a_new_tty_name_keeps_the_conversation_and_stamps_later_frames(
    ctx: CliContext,
) -> None:
    changed = ctx.with_tty_name("tty9")
    assert (changed.tty_name, changed.talk.phase) == ("tty9", TalkPhase.INVITING)


async def test_a_new_tty_name_stamps_later_frames() -> None:
    relay = MagicMock(spec=NatsRelay)
    nc = AsyncMock()
    relay.get_nc = AsyncMock(return_value=nc)
    relay.talk_notify_subject = MagicMock(return_value="biff.talk.notify.eric")
    context = CliContext(
        relay=relay,
        config=BiffConfig(user="kai", repo_name="test"),
        session_key="kai:abc12345",
        user="kai",
        tty="abc12345",
        tty_name="tty1",
    )
    changed = context.with_tty_name("tty9")
    await changed.talk.sender.send_end(to_key="eric:def67890")
    assert json.loads(nc.publish.call_args[0][1])["from_tty"] == "tty9"


def test_unchanged_org_repos_return_the_same_context(ctx: CliContext) -> None:
    assert ctx.with_org_repos(ctx.org_repos) is ctx


def test_an_unchanged_tty_name_returns_the_same_context(ctx: CliContext) -> None:
    assert ctx.with_tty_name(ctx.tty_name) is ctx


def test_the_changed_context_shares_the_talk_state(ctx: CliContext) -> None:
    assert ctx.with_org_repos(frozenset()).talk is ctx.talk


def test_a_context_built_without_a_tty_name_has_an_empty_one(tmp_path: Path) -> None:
    context = CliContext(
        relay=LocalRelay(tmp_path),
        config=BiffConfig(user="kai", repo_name="test"),
        session_key="kai:abc12345",
        user="kai",
        tty="abc12345",
    )
    assert context.tty_name == ""
