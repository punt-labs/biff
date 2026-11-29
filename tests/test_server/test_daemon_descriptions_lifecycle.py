"""DaemonDescriptions over time: timers, a silent biffd, a closed display, bad input."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, cast

import pytest
from fastmcp.exceptions import ToolError

from biff.models import WallPost
from biff.server.arrivals_snapshot import ArrivalsSnapshot
from biff.server.daemon_calls import DaemonCalls
from biff.server.talk_description import TALK_BASE_DESCRIPTION
from biff.server.tools.wall import WALL_BASE_DESCRIPTION
from biff.unread import read_session_unread
from tests.test_server.test_daemon_descriptions import _Rig, _silent, _snapshot

if TYPE_CHECKING:
    from pathlib import Path

    from pydantic import JsonValue

    from biff.server.mcp_link import Reply


@dataclass(frozen=True)
class _Answer:
    """What biffd answers ``arrivals``."""

    data: dict[str, object]


_QUIET: dict[str, object] = {
    "mark": 0,
    "unread": 0,
    "wall": None,
    "invites": [],
    "talk_pending": 0,
}


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Rig:
    monkeypatch.setattr("biff.integration.vox.speak_fire_and_forget", _silent)
    return _Rig(tmp_path)


def _wall_for(seconds: float) -> dict[str, object]:
    wall = WallPost(
        text="freeze",
        from_user="eric",
        from_tty="tty1",
        expires_at=datetime.now(UTC) + timedelta(seconds=seconds),
    )
    return cast("dict[str, object]", wall.model_dump(mode="json"))


def _answering(
    monkeypatch: pytest.MonkeyPatch, answer: object, asked: list[str] | None = None
) -> None:
    async def ask(_self: DaemonCalls, method: str, **_params: JsonValue) -> Reply:
        if asked is not None:
            asked.append(method)
        if isinstance(answer, Exception):
            raise answer
        return cast("Reply", answer)

    monkeypatch.setattr(DaemonCalls, "ask", ask)


async def _until(rig: _Rig, tool: str, text: str) -> None:
    async with asyncio.timeout(3):
        while await rig.said(tool) != text:
            await asyncio.sleep(0.05)


async def test_a_timer_does_not_drop_an_answer_asked_for_before_it(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = asyncio.Event()

    async def held(_self: DaemonCalls, _method: str, **_params: JsonValue) -> Reply:
        await release.wait()
        return cast("Reply", _Answer({**_QUIET, "unread": 1}))

    monkeypatch.setattr(DaemonCalls, "ask", held)
    await rig.shown.show(_snapshot(wall=_wall_for(0.3)), rig.shown.ticket())
    refreshing = asyncio.create_task(rig.shown.refresh())

    await _until(rig, "wall", WALL_BASE_DESCRIPTION)  # the timer ran meanwhile
    release.set()
    await refreshing

    assert "(1 unread)" in await rig.said("read_messages")


async def test_a_wall_and_an_invite_expire_though_biffd_cannot_be_asked(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []
    _answering(monkeypatch, ToolError("biffd is not running"), asked)
    monkeypatch.setattr("biff.server.daemon_descriptions.PENDING_INVITE_TTL", 0.2)

    await rig.shown.show(
        _snapshot(wall=_wall_for(0.5), invites=[{"from": "eric", "tty": "tty1"}]),
        rig.shown.ticket(),
    )

    await _until(rig, "wall", WALL_BASE_DESCRIPTION)
    assert len(asked) >= 2  # the timer was set again after the first failure


async def test_the_tty_name_of_the_old_session_is_never_written_for_the_new(
    rig: _Rig,
) -> None:
    await rig.shown.show(_snapshot(tty_name="old"), rig.shown.ticket())
    first = read_session_unread(rig.unread)
    await rig.shown.show(_snapshot(tty_name="new"), rig.shown.ticket())
    second = read_session_unread(rig.unread)

    assert (first and first.tty_name, second and second.tty_name) == ("old", "new")


async def test_a_closed_display_writes_nothing_and_asks_nothing(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []
    _answering(monkeypatch, _Answer(_QUIET), asked)
    monkeypatch.setattr("biff.server.daemon_descriptions.PENDING_INVITE_TTL", 0.2)
    await rig.shown.show(
        _snapshot(wall=_wall_for(0.3), invites=[{"from": "eric", "tty": "tty1"}]),
        rig.shown.ticket(),
    )
    rig.unread.unlink()

    rig.shown.close()
    await asyncio.sleep(0.6)  # past the wall's end and the invite's
    await rig.shown.show(_snapshot(unread=5), rig.shown.ticket())

    assert (rig.unread.exists(), asked) == (False, [])


async def test_a_display_that_is_open_again_writes_again(rig: _Rig) -> None:
    rig.shown.close()
    rig.shown.open()

    await rig.shown.show(_snapshot(unread=2), rig.shown.ticket())

    shown = read_session_unread(rig.unread)
    assert shown is not None
    assert shown.count == 2


@pytest.mark.parametrize("missing", ["wall", "invites", "talk_pending"])
async def test_a_reply_missing_a_field_keeps_the_last_good_display(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    await rig.shown.show(_snapshot(unread=3), rig.shown.ticket())
    reply = {k: v for k, v in _QUIET.items() if k != missing}
    _answering(monkeypatch, _Answer(reply))

    await rig.shown.refresh()

    assert "(3 unread)" in await rig.said("read_messages")


@pytest.mark.parametrize(
    "bad",
    [
        {"mark": "zz"},
        {"unread": "9" * 5000},
        {"unread": 10**30},
        {"unread": True},
        {"mesg": "false"},
        {"plan": {"a": 1}},
        {"partner": 7},
        {"invites": [{"from": 1, "tty": "t"}]},
        {"wall": None, "invites": "eric"},
    ],
)
async def test_a_reply_of_the_wrong_type_is_rejected_and_the_display_kept(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch, bad: dict[str, object]
) -> None:
    await rig.shown.show(_snapshot(unread=3), rig.shown.ticket())
    _answering(monkeypatch, _Answer({**_QUIET, **bad}))

    await rig.shown.refresh()

    assert "(3 unread)" in await rig.said("read_messages")
    with pytest.raises(ValueError, match="cannot read"):
        ArrivalsSnapshot.of({**_QUIET, **bad})


async def test_a_partner_name_of_ten_megabytes_makes_a_short_description(
    rig: _Rig,
) -> None:
    await rig.shown.show(
        _snapshot(phase="connected", partner="x" * 10_000_000, partner_tty="y" * 5000),
        rig.shown.ticket(),
    )

    assert len(await rig.said("talk")) < 400


async def test_a_plan_is_cleaned_and_bounded_in_the_status_file(rig: _Rig) -> None:
    await rig.shown.show(
        _snapshot(plan="a\x1b[31mred\x07" + "p" * 5000), rig.shown.ticket()
    )

    shown = read_session_unread(rig.unread)

    assert shown is not None
    assert ("\x1b" in shown.plan, "\x07" in shown.plan, len(shown.plan) <= 200) == (
        False,
        False,
        True,
    )


async def test_a_wall_text_is_bounded_in_the_description(rig: _Rig) -> None:
    wall = _wall_for(60)
    wall["text"] = "w" * 512  # the longest a wall can be on the wire
    huge = {**wall, "text": "w" * 512}

    await rig.shown.show(_snapshot(wall=huge), rig.shown.ticket())

    assert len(await rig.said("wall")) < 700
    assert await rig.said("talk") == TALK_BASE_DESCRIPTION
