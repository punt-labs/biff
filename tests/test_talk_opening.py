"""An invite's opening line: held, sent once, settled only for its own hold."""

from __future__ import annotations

import asyncio

import pytest

from biff.talk_opening import TalkOpening
from biff.talk_types import MAX_BODY_LEN


class _Relay:
    """Records published lines; can fail, or wait until released."""

    def __init__(self, error: BaseException | None = None) -> None:
        self.lines: list[str] = []
        self.error = error
        self.gate: asyncio.Event | None = None
        self.entered = asyncio.Event()

    async def publish(self, line: str) -> None:
        self.entered.set()
        if self.gate is not None:
            await self.gate.wait()
        if self.error is not None:
            raise self.error
        self.lines.append(line)


def _holding(line: str) -> TalkOpening:
    opening = TalkOpening()
    opening.hold(line)
    return opening


def test_a_new_opening_holds_nothing() -> None:
    opening = TalkOpening()
    assert (opening.held, opening.take_sent()) == ("", "")


def test_a_held_line_is_cut_to_the_body_limit() -> None:
    assert _holding("x" * (MAX_BODY_LEN + 9)).held == "x" * MAX_BODY_LEN


async def test_a_sent_line_is_published_once_and_reported_once() -> None:
    """talk.tex SettleOpeningSent."""
    opening, relay = _holding("hi"), _Relay()
    await opening.send(relay.publish)
    await opening.send(relay.publish)
    assert relay.lines == ["hi"]
    assert (opening.held, opening.take_sent(), opening.take_sent()) == ("", "hi", "")


async def test_nothing_held_publishes_nothing() -> None:
    relay = _Relay()
    await TalkOpening().send(relay.publish)
    assert relay.lines == []


async def test_an_unreachable_relay_holds_the_line_again() -> None:
    """talk.tex SettleOpeningFailed."""
    opening = _holding("hi")
    await opening.send(_Relay(TimeoutError("wedged")).publish)
    assert (opening.held, opening.take_sent()) == ("hi", "")


async def test_a_bug_drops_the_line_and_propagates() -> None:
    """Held again, the line would fail every later read after its drain."""
    opening = _holding("hi")
    with pytest.raises(RuntimeError):
        await opening.send(_Relay(RuntimeError("a bug")).publish)
    assert (opening.held, opening.sending, opening.take_sent()) == ("", "", "")


async def test_a_line_in_flight_shows_as_sending_until_it_settles() -> None:
    opening, relay = _holding("hi"), _Relay()
    relay.gate = asyncio.Event()
    task = asyncio.create_task(opening.send(relay.publish))
    await relay.entered.wait()
    assert (opening.held, opening.sending) == ("", "hi")
    relay.gate.set()
    await task
    assert (opening.sending, opening.take_sent()) == ("", "hi")


async def test_a_send_cancelled_before_it_runs_leaves_the_line_held() -> None:
    """A task cancelled before its first step must not strand the line."""
    opening, relay = _holding("hi"), _Relay()
    task = asyncio.create_task(opening.send(relay.publish))
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert (relay.lines, opening.held, opening.sending) == ([], "hi", "")


async def test_two_sends_made_before_either_runs_publish_the_line_once() -> None:
    opening, relay = _holding("hi"), _Relay()
    await asyncio.gather(opening.send(relay.publish), opening.send(relay.publish))
    assert relay.lines == ["hi"]


async def test_a_send_made_before_a_new_invite_leaves_the_new_line_held() -> None:
    """A send made for the old talk must not publish the new invite's line."""
    opening, relay = _holding("first"), _Relay()
    pending = opening.send(relay.publish)
    opening.clear()
    opening.hold("second")
    await pending
    assert (relay.lines, opening.held, opening.sending) == ([], "second", "")


async def test_a_send_made_before_the_talk_ended_publishes_nothing() -> None:
    """The send was made for the old talk; once it ends, nothing may go."""
    opening, relay = _holding("hi"), _Relay()
    pending = opening.send(relay.publish)
    opening.clear()
    await pending
    assert (relay.lines, opening.held, opening.sending) == ([], "", "")


async def test_a_cancelled_send_holds_the_line_again() -> None:
    opening, relay = _holding("hi"), _Relay()
    relay.gate = asyncio.Event()
    task = asyncio.create_task(opening.send(relay.publish))
    await relay.entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert opening.held == "hi"


async def test_a_line_being_sent_is_not_sent_again_meanwhile() -> None:
    opening, relay = _holding("hi"), _Relay()
    relay.gate = asyncio.Event()
    first = asyncio.create_task(opening.send(relay.publish))
    await relay.entered.wait()
    await opening.send(relay.publish)  # a read running during the accept's send
    relay.gate.set()
    await first
    assert relay.lines == ["hi"]


@pytest.mark.parametrize("error", [None, TimeoutError("wedged")])
async def test_a_send_that_ends_after_a_new_invite_leaves_the_new_line_alone(
    error: BaseException | None,
) -> None:
    opening, relay = _holding("first"), _Relay(error)
    relay.gate = asyncio.Event()
    task = asyncio.create_task(opening.send(relay.publish))
    await relay.entered.wait()
    opening.clear()  # the talk ended
    opening.hold("second")  # and the same partner was invited again
    relay.gate.set()
    await task
    assert (opening.held, opening.take_sent()) == ("second", "")


async def test_a_send_that_ends_after_the_talk_ended_reports_nothing() -> None:
    """talk.tex SettleOpeningLate."""
    opening, relay = _holding("hi"), _Relay(TimeoutError("wedged"))
    relay.gate = asyncio.Event()
    task = asyncio.create_task(opening.send(relay.publish))
    await relay.entered.wait()
    opening.clear()
    relay.gate.set()
    await task
    assert (opening.held, opening.take_sent()) == ("", "")


async def test_a_send_closed_mid_publish_holds_the_line_again() -> None:
    """A coroutine closed at shutdown must not leave the line marked as sending."""
    opening, relay = _holding("hi"), _Relay()
    relay.gate = asyncio.Event()
    pending = opening.send(relay.publish)
    pending.send(None)  # runs until the publish waits on the gate
    pending.close()
    assert (opening.held, opening.sending) == ("hi", "")


async def test_a_superseded_line_that_fails_is_reported_not_held_again() -> None:
    """talk.tex SettleOpeningSupersededFailed: a superseded line never goes later."""
    opening, relay = _holding("first"), _Relay(TimeoutError("wedged"))
    relay.gate = asyncio.Event()
    task = asyncio.create_task(opening.send(relay.publish))
    await relay.entered.wait()
    opening.forget_held()  # the accept superseded it while it was being sent
    relay.gate.set()
    await task
    assert (opening.held, opening.take_failed()) == ("", "first")
    assert opening.take_failed() == ""


async def test_a_line_a_bug_dropped_is_reported_once() -> None:
    opening, relay = _holding("first"), _Relay(ValueError("a bug"))
    with pytest.raises(ValueError, match="a bug"):
        await opening.send(relay.publish)
    assert (opening.held, opening.take_failed()) == ("", "first")
