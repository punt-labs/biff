"""The outbox: a talk's lines go in order, and each is reported exactly once."""

from __future__ import annotations

import asyncio

import pytest

from biff.daemon.domain.talk_handoff import Handoff
from biff.daemon.operations.talk_outbox import LineReports, Outbox, Outgoing
from biff.wire.line_report import LineReport
from biff.wire.talk_types import MAX_BODY_LEN


class _Relay:
    """A publish that records lines, refuses or cuts off on demand.

    ``cut_off`` cuts the publish off after the line was handed to the relay;
    ``cut_off_early`` cuts it off while the connection is still being dialled.
    """

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.refuse = False
        self.cut_off = False
        self.cut_off_early = False
        self.gate: asyncio.Event | None = None

    async def __call__(self, entry: Outgoing, handoff: Handoff) -> None:
        if self.gate is not None:
            await self.gate.wait()
        if self.refuse:
            raise ConnectionError("relay down")
        if self.cut_off_early:
            raise asyncio.CancelledError
        handoff.mark()
        if self.cut_off:
            raise asyncio.CancelledError
        self.sent.append(entry.line)


def _outbox() -> tuple[Outbox, LineReports]:
    reports = LineReports()
    return Outbox(reports, asyncio.Lock()), reports


def _report(line: str, outcome: str) -> LineReport:
    return LineReport.model_validate(
        {"line": line, "partner": "eric:tty1", "outcome": outcome}
    )


def _add(outbox: Outbox, line: str) -> Outgoing:
    return outbox.add(line, partner="eric:tty1", key="eric:k")


def test_direct_accept_lines_cannot_overflow_the_outbox() -> None:
    outbox, reports = _outbox()
    accepted = tuple(_add(outbox, str(i)) for i in range(100))
    for i in range(3):
        line = f"accept {i}"
        rejected = _add(outbox, line)
        assert reports.take_for((rejected,)) == (_report(line, "not_sent"),)
    assert outbox.waiting == accepted
    assert reports.take() == ()


async def test_lines_go_in_the_order_they_were_queued() -> None:
    outbox, reports = _outbox()
    relay = _Relay()
    _add(outbox, "first")
    _add(outbox, "second")
    await outbox.drain(relay)
    assert relay.sent == ["first", "second"]
    assert reports.take() == (_report("first", "sent"), _report("second", "sent"))
    assert reports.take() == ()


async def test_a_refused_line_stays_at_the_head_and_holds_the_rest() -> None:
    outbox, reports = _outbox()
    relay = _Relay()
    first, second = _add(outbox, "first"), _add(outbox, "second")
    relay.refuse = True
    await outbox.drain(relay)
    assert list(outbox.waiting) == [first, second]
    assert reports.take() == ()
    relay.refuse = False
    await outbox.drain(relay)
    assert relay.sent == ["first", "second"]
    assert outbox.waiting == ()


async def test_a_line_cut_off_after_the_handoff_may_have_been_sent() -> None:
    outbox, reports = _outbox()
    relay = _Relay()
    _add(outbox, "first")
    second = _add(outbox, "second")
    relay.cut_off = True
    with pytest.raises(asyncio.CancelledError):
        await outbox.drain(relay)
    assert reports.take() == (_report("first", "maybe_sent"),)
    assert outbox.waiting == (second,)
    relay.cut_off = False
    await outbox.drain(relay)
    assert relay.sent == ["second"]


async def test_a_line_cut_off_before_the_handoff_stays_at_the_head() -> None:
    outbox, reports = _outbox()
    relay = _Relay()
    first, second = _add(outbox, "first"), _add(outbox, "second")
    relay.cut_off_early = True
    with pytest.raises(asyncio.CancelledError):
        await outbox.drain(relay)
    assert reports.take() == ()
    assert outbox.waiting == (first, second)
    relay.cut_off_early = False
    await outbox.drain(relay)
    assert relay.sent == ["first", "second"]


async def test_a_line_cut_off_before_the_handoff_after_close_is_not_sent() -> None:
    outbox, reports = _outbox()
    relay = _Relay()
    relay.gate = asyncio.Event()
    _add(outbox, "flying")
    task = asyncio.create_task(outbox.drain(relay))
    await asyncio.sleep(0)
    outbox.close()
    relay.cut_off_early = True
    relay.gate.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert reports.take() == (_report("flying", "not_sent"),)


async def test_outboxes_sharing_a_lock_send_one_line_at_a_time() -> None:
    lock, reports = asyncio.Lock(), LineReports()
    old, new = Outbox(reports, lock), Outbox(reports, lock)
    relay = _Relay()
    relay.gate = asyncio.Event()
    _add(old, "old talk line")
    stalled = asyncio.create_task(old.drain(relay))
    await asyncio.sleep(0)
    old.close()
    _add(new, "new talk line")
    following = asyncio.create_task(new.drain(relay))
    await asyncio.sleep(0)
    assert new.in_flight is None
    relay.gate.set()
    await asyncio.gather(stalled, following)
    assert relay.sent == ["old talk line", "new talk line"]


async def test_holds_a_line_in_flight_or_already_sent_in_this_talk() -> None:
    outbox, _reports = _outbox()
    relay = _Relay()
    relay.gate = asyncio.Event()
    _add(outbox, "flying")
    task = asyncio.create_task(outbox.drain(relay))
    await asyncio.sleep(0)
    assert outbox.holds("flying")
    relay.gate.set()
    await task
    assert outbox.holds("flying")
    assert not outbox.holds("never queued")


async def test_a_claimed_report_is_left_for_its_claimant() -> None:
    outbox, reports = _outbox()
    relay = _Relay()
    mine = _add(outbox, "mine")
    _add(outbox, "other")
    reports.claim((mine,))
    await outbox.drain(relay)
    assert reports.take() == (_report("other", "sent"),)
    assert reports.take_for((mine,)) == (_report("mine", "sent"),)
    assert reports.take() == ()


async def test_a_released_claim_goes_to_the_next_take() -> None:
    outbox, reports = _outbox()
    relay = _Relay()
    mine = _add(outbox, "mine")
    reports.claim((mine,))
    await outbox.drain(relay)
    reports.release((mine,))
    assert reports.take() == (_report("mine", "sent"),)


async def test_close_reports_every_queued_line_as_not_sent() -> None:
    outbox, reports = _outbox()
    _add(outbox, "first")
    _add(outbox, "second")
    outbox.close()
    assert reports.take() == (
        _report("first", "not_sent"),
        _report("second", "not_sent"),
    )
    assert outbox.waiting == ()
    relay = _Relay()
    await outbox.drain(relay)
    assert relay.sent == []


async def test_a_line_queued_after_close_is_not_sent() -> None:
    outbox, reports = _outbox()
    outbox.close()
    _add(outbox, "late")
    assert reports.take() == (_report("late", "not_sent"),)


@pytest.mark.parametrize(
    ("refuse", "cut_off", "outcome"),
    [(False, False, "sent"), (True, False, "not_sent"), (False, True, "maybe_sent")],
)
async def test_a_send_in_flight_at_close_reports_its_real_outcome(
    *, refuse: bool, cut_off: bool, outcome: str
) -> None:
    outbox, reports = _outbox()
    relay = _Relay()
    relay.gate = asyncio.Event()
    flying = _add(outbox, "flying")
    _add(outbox, "queued")
    task = asyncio.create_task(outbox.drain(relay))
    await asyncio.sleep(0)
    assert [outbox.in_flight] == [flying]
    outbox.close()
    assert reports.take() == (_report("queued", "not_sent"),)
    relay.refuse, relay.cut_off = refuse, cut_off
    relay.gate.set()
    if cut_off:
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        await task
    assert outbox.in_flight is None
    assert reports.take() == (_report("flying", outcome),)


async def test_drain_if_free_skips_while_another_drain_holds_the_queue() -> None:
    outbox, reports = _outbox()
    relay = _Relay()
    relay.gate = asyncio.Event()
    _add(outbox, "first")
    task = asyncio.create_task(outbox.drain(relay))
    await asyncio.sleep(0)
    _add(outbox, "second")
    await outbox.drain_if_free(relay)
    assert relay.sent == []
    relay.gate.set()
    await task
    assert relay.sent == ["first", "second"]
    assert [r.line for r in reports.take()] == ["first", "second"]


async def test_a_drain_waits_for_one_in_progress_and_sends_its_line_after() -> None:
    outbox, _reports = _outbox()
    relay = _Relay()
    relay.gate = asyncio.Event()
    _add(outbox, "first")
    task = asyncio.create_task(outbox.drain(relay))
    await asyncio.sleep(0)
    _add(outbox, "second")
    waiter = asyncio.create_task(outbox.drain(relay))
    await asyncio.sleep(0)
    relay.gate.set()
    await asyncio.gather(task, waiter)
    assert relay.sent == ["first", "second"]


async def test_take_for_takes_only_its_own_entries() -> None:
    outbox, reports = _outbox()
    relay = _Relay()
    mine = _add(outbox, "same")
    theirs = _add(outbox, "same")
    await outbox.drain(relay)
    assert reports.take_for((mine,)) == (_report("same", "sent"),)
    assert reports.take_for((mine,)) == ()
    assert reports.take_for((theirs,)) == (_report("same", "sent"),)
    assert reports.take() == ()


async def test_a_line_is_cut_to_the_body_limit_once_it_is_queued() -> None:
    outbox, _reports = _outbox()
    entry = _add(outbox, "x" * (MAX_BODY_LEN + 5))
    assert entry.line == "x" * MAX_BODY_LEN
    assert outbox.holds("x" * (MAX_BODY_LEN + 9))
    assert not outbox.holds("y")


async def test_a_drain_if_free_leaves_this_talks_holder_to_send() -> None:
    outbox, _reports = _outbox()
    relay = _Relay()
    _add(outbox, "first")
    async with outbox.holding():
        await outbox.drain_if_free(relay)
        assert relay.sent == []
    await outbox.drain(relay)
    assert relay.sent == ["first"]


async def test_a_drain_if_free_waits_for_another_talks_holder() -> None:
    reports = LineReports()
    lock = asyncio.Lock()
    ended, current = Outbox(reports, lock), Outbox(reports, lock)
    relay = _Relay()
    _add(current, "mine")
    release = asyncio.Event()

    async def hold() -> None:
        async with ended.holding():
            await release.wait()

    holder = asyncio.create_task(hold())
    await asyncio.sleep(0)
    waiter = asyncio.create_task(current.drain_if_free(relay))
    await asyncio.sleep(0)
    assert relay.sent == []
    release.set()
    await asyncio.gather(holder, waiter)
    assert relay.sent == ["mine"]
