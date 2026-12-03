"""An invite's opening line: held, sent once, settled only for its own hold."""

from __future__ import annotations

import asyncio
import logging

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
    """talk.tex SettleOpeningDropped: held again, it would fail every later read."""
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


async def test_a_send_cancelled_mid_publish_is_reported_not_held_again() -> None:
    """talk.tex SettleOpeningDropped: the relay may have queued the frame."""
    opening, relay = _holding("hi"), _Relay()
    relay.gate = asyncio.Event()
    task = asyncio.create_task(opening.send(relay.publish))
    await relay.entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert (opening.held, opening.take_failed()) == ("", ("hi",))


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
    assert opening.held == "second"  # the old send's outcome is only reported


async def test_a_send_closed_mid_publish_is_reported_not_held_again() -> None:
    """Closed or cancelled inside the publish, the line may already have gone.

    The relay may have queued the frame before the wait was cut short, so
    sending it again could send it twice: the line is reported, not held.
    """
    opening, relay = _holding("hi"), _Relay()
    relay.gate = asyncio.Event()
    pending = opening.send(relay.publish)
    pending.send(None)  # runs until the publish waits on the gate
    pending.close()
    assert (opening.held, opening.sending, opening.take_failed()) == ("", "", ("hi",))


async def test_a_superseded_line_that_fails_is_reported_not_held_again() -> None:
    """talk.tex SettleOpeningSupersededFailed: never held again, and not sent.

    The relay refused the frame, so the line is reported as one that could
    not be sent, not as one that may have reached them.
    """
    opening, relay = _holding("first"), _Relay(TimeoutError("wedged"))
    relay.gate = asyncio.Event()
    task = asyncio.create_task(opening.send(relay.publish))
    await relay.entered.wait()
    assert opening.take_held() == ""  # the accept overtook it in flight
    relay.gate.set()
    await task
    assert (opening.held, opening.take_failed()) == ("", ())
    assert opening.take_unposted() == ("first",)
    assert opening.take_unposted() == ()


def test_a_line_reported_unposted_from_outside_is_named_once() -> None:
    """An accept's own line that never left is reported as not sent."""
    opening = TalkOpening()
    opening.report_unposted("")
    opening.report_unposted("own")
    opening.report_unposted("old", earlier=True)
    assert (opening.take_unposted(), opening.take_earlier_unposted()) == (
        ("own",),
        ("old",),
    )
    assert (opening.take_unposted(), opening.take_failed()) == ((), ())


async def test_a_line_given_back_by_a_failed_accept_is_held_again() -> None:
    """The accept never went, so a refused send is not overtaken: it holds again."""
    opening, relay = _holding("first"), _Relay(TimeoutError("wedged"))
    relay.gate = asyncio.Event()
    task = asyncio.create_task(opening.send(relay.publish))
    await relay.entered.wait()
    opening.give_back(opening.take_held())  # the accept was refused
    relay.gate.set()
    await task
    assert (opening.held, opening.take_failed()) == ("first", ())


def test_a_held_line_given_back_waits_for_the_accept_as_before() -> None:
    opening = _holding("first")
    hold = opening.hold_number
    opening.give_back(opening.take_held())
    assert (opening.held, opening.hold_number) == ("first", hold)


async def test_a_line_a_bug_dropped_is_reported_once() -> None:
    opening, relay = _holding("first"), _Relay(ValueError("a bug"))
    with pytest.raises(ValueError, match="a bug"):
        await opening.send(relay.publish)
    assert (opening.held, opening.take_failed()) == ("", ("first",))


def test_a_line_still_held_when_the_talk_ends_is_reported() -> None:
    """It never left, so it is unposted, not a line that may have gone."""
    opening = _holding("hello bob")
    opening.clear()
    assert (opening.held, opening.take_failed()) == ("", ())
    assert opening.take_unposted() == ("hello bob",)
    assert opening.take_unposted() == ()


async def test_reports_not_yet_taken_survive_the_end() -> None:
    opening = _holding("hi")
    await opening.send(_Relay().publish)  # sent; the read has not reported it yet
    opening.clear()
    assert opening.take_sent() == "hi"


@pytest.mark.parametrize("error", [None, TimeoutError("wedged")])
async def test_a_line_in_flight_when_the_talk_ends_is_reported_then_only(
    error: BaseException | None,
) -> None:
    """talk.tex LocalEnd, SettleOpeningLate: named at the end, never again.

    Whatever the late outcome, it must not surface in a later talk.
    """
    opening, relay = _holding("hi"), _Relay(error)
    relay.gate = asyncio.Event()
    task = asyncio.create_task(opening.send(relay.publish))
    await relay.entered.wait()
    opening.clear()
    assert opening.take_failed() == ("hi",)
    relay.gate.set()
    await task
    assert (opening.take_sent(), opening.take_failed(), opening.held) == ("", (), "")


async def test_a_new_invite_names_a_sent_report_as_the_last_talks() -> None:
    """A sent line nobody reported reached its partner: it is never this talk's."""
    opening = _holding("for eric")
    await opening.send(_Relay().publish)
    opening.clear()
    opening.hold("for priya")
    assert opening.take_sent() == ""
    assert opening.take_earlier_sent() == ("for eric",)
    assert opening.take_earlier_sent() == ()


def test_a_line_longer_than_the_limit_is_the_same_line_once_held() -> None:
    long = "x" * (MAX_BODY_LEN + 5)
    assert TalkOpening.same_line(_holding(long).held, long)


def test_a_line_the_accept_carries_leaves_the_opening() -> None:
    opening = _holding("first")
    assert (opening.take_held(), opening.held, opening.take_failed()) == (
        "first",
        "",
        (),
    )


def test_lines_reported_failed_from_outside_queue_up() -> None:
    opening = TalkOpening()
    opening.report_failed("first")
    opening.report_failed("")
    opening.report_failed("second")
    assert opening.take_failed() == ("first", "second")


async def test_a_send_cut_off_mid_publish_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    opening, relay = _holding("hi"), _Relay()
    relay.gate = asyncio.Event()
    task = asyncio.create_task(opening.send(relay.publish))
    await relay.entered.wait()
    task.cancel()
    with caplog.at_level(logging.INFO, logger="biff.talk_opening"):
        await asyncio.gather(task, return_exceptions=True)
    assert "may not have been sent: hi" in caplog.text


async def test_an_unreachable_relay_is_logged_with_its_cause(
    caplog: pytest.LogCaptureFixture,
) -> None:
    opening, relay = _holding("hi"), _Relay(OSError("connection refused"))
    with caplog.at_level(logging.INFO, logger="biff.talk_opening"):
        await opening.send(relay.publish)
    assert "connection refused" in caplog.text


async def test_an_overtaken_mark_does_not_outlive_its_talk() -> None:
    """A later talk's unreachable relay holds its own line again."""
    opening, relay = _holding("first"), _Relay()
    relay.gate = asyncio.Event()
    task = asyncio.create_task(opening.send(relay.publish))
    await relay.entered.wait()
    opening.take_held()  # an accept overtakes the send in flight
    opening.clear()  # then the talk ends
    relay.gate.set()
    await task
    opening.hold("second")
    await opening.send(_Relay(TimeoutError("wedged")).publish)
    assert opening.held == "second"


def test_a_new_invite_moves_untaken_reports_to_the_earlier_talk() -> None:
    opening = TalkOpening()
    opening.report_failed("old")
    opening.hold("new")
    assert (opening.take_failed(), opening.take_earlier()) == ((), ("old",))
    assert opening.take_earlier() == ()


def test_a_line_whose_talk_is_over_is_reported_as_earlier() -> None:
    opening = _holding("current")
    opening.report_failed("old", earlier=True)
    opening.report_failed("")
    assert (opening.take_failed(), opening.take_earlier()) == ((), ("old",))
    assert opening.held == "current"


def test_an_unsent_line_is_reported_once() -> None:
    opening = TalkOpening()
    opening.report_unsent("typed")
    opening.report_unsent("")
    assert opening.take_unsent() == ("typed",)
    assert opening.take_unsent() == ()


async def test_a_line_cut_off_mid_publish_is_still_reported_as_failed() -> None:
    opening = _holding("first")

    async def cut_off(_line: str) -> None:
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await opening.send(cut_off)
    assert (opening.take_failed(), opening.take_unposted()) == (("first",), ())


async def test_a_line_the_relay_refused_is_unposted_when_the_talk_ends() -> None:
    opening = _holding("first")
    await opening.send(_Relay(TimeoutError("down")).publish)
    assert opening.held == "first"
    opening.clear()
    assert (opening.take_failed(), opening.take_unposted()) == ((), ("first",))


def test_a_new_talk_carries_an_untaken_unposted_line_to_the_earlier_reports() -> None:
    opening = _holding("old")
    opening.clear()
    opening.start()
    assert (opening.take_unposted(), opening.take_failed()) == ((), ())
    assert opening.take_earlier() == ()
    assert opening.take_earlier_unposted() == ("old",)
    assert opening.take_earlier_unposted() == ()
