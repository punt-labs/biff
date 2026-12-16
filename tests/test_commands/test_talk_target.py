"""A talk address resolves to a live session and the invite it answers, if any."""

from __future__ import annotations

import pytest

from biff.daemon.operations._talk_target import TalkTarget
from biff.daemon.operations.cli_context import CliContext
from biff.wire.models import UserSession

_ERIC_KEY = "eric:erichex1"


async def _register_eric(
    ctx: CliContext, tty: str = "erichex1", name: str = "tty2"
) -> None:
    await ctx.relay.update_session(
        UserSession(user="eric", tty=tty, tty_name=name, repo="test")
    )


def _invite_from_eric(ctx: CliContext) -> None:
    ctx.talk.receive(
        {
            "type": "invite",
            "from": "eric",
            "from_tty": "tty2",
            "from_key": _ERIC_KEY,
            "body": "wants to talk",
            "to_key": ctx.session_key,
        }
    )
    ctx.talk.drain_for_agent()


async def test_a_bare_name_resolves_to_the_session_that_invited(
    ctx: CliContext,
) -> None:
    await _register_eric(ctx)
    await _register_eric(ctx, tty="erichex2", name="tty3")
    _invite_from_eric(ctx)

    target = await TalkTarget.resolve(ctx, "eric")

    assert target.relay_key == _ERIC_KEY
    assert target.pending is not None
    assert target.pending.session_key == _ERIC_KEY


async def test_an_address_of_another_session_answers_no_invite(
    ctx: CliContext,
) -> None:
    await _register_eric(ctx)
    await _register_eric(ctx, tty="erichex2", name="tty3")
    _invite_from_eric(ctx)

    target = await TalkTarget.resolve(ctx, "@eric:tty3")

    assert target.relay_key == "eric:erichex2"
    assert target.pending is None
    assert "eric" in ctx.talk.inbox.pending_invites  # peeked, never consumed


async def test_an_address_with_no_live_session_is_refused(ctx: CliContext) -> None:
    with pytest.raises(ValueError, match="not online"):
        await TalkTarget.resolve(ctx, "@eric:tty2")


async def test_an_untouched_invite_has_not_changed(ctx: CliContext) -> None:
    await _register_eric(ctx)
    _invite_from_eric(ctx)

    target = await TalkTarget.resolve(ctx, "@eric:tty2")

    assert not target.invite_changed(ctx)


async def test_an_invite_withdrawn_after_resolving_has_changed(
    ctx: CliContext,
) -> None:
    await _register_eric(ctx)
    _invite_from_eric(ctx)
    target = await TalkTarget.resolve(ctx, "@eric:tty2")

    ctx.talk.inbox.consume_pending_invite("eric")

    assert target.invite_changed(ctx)


async def test_a_call_answering_no_invite_never_reports_a_change(
    ctx: CliContext,
) -> None:
    await _register_eric(ctx)

    target = await TalkTarget.resolve(ctx, "@eric:tty2")

    assert target.pending is None
    assert not target.invite_changed(ctx)
