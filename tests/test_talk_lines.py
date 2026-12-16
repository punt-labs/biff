"""A session's talk lines: one outbox per talk, one line in flight per session."""

from __future__ import annotations

import asyncio

from biff.daemon.domain.talk_handoff import Handoff
from biff.daemon.operations.talk_lines import TalkLines
from biff.daemon.operations.talk_outbox import Outgoing
from biff.wire.line_report import LineReport


class _Publish:
    """A publish that records each line, and holds it at a gate when one is set."""

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.gate: asyncio.Event | None = None
        self.started = asyncio.Event()

    async def __call__(self, entry: Outgoing, handoff: Handoff) -> None:
        self.started.set()
        if self.gate is not None:
            await self.gate.wait()
        handoff.mark()
        self.sent.append(entry.line)


def _report(line: str, outcome: str) -> LineReport:
    return LineReport.model_validate(
        {"line": line, "partner": "eric:tty1", "outcome": outcome}
    )


def _add(lines: TalkLines, line: str) -> Outgoing:
    return lines.outbox.add(line, partner="eric:tty1", key="eric:k")


async def test_the_current_talks_lines_go_and_are_reported() -> None:
    publish = _Publish()
    lines = TalkLines(publish)
    _add(lines, "hi")
    await lines.sending()
    assert publish.sent == ["hi"]
    assert lines.reports.take() == (_report("hi", "sent"),)


async def test_a_renewed_talk_never_sends_the_last_talks_waiting_lines() -> None:
    publish = _Publish()
    lines = TalkLines(publish)
    _add(lines, "old")
    ended = lines.outbox
    lines.renew()
    assert lines.outbox is not ended
    await lines.sending()
    assert publish.sent == []
    assert lines.reports.take() == (_report("old", "not_sent"),)


async def test_sending_is_bound_to_the_talk_it_was_asked_for() -> None:
    publish = _Publish()
    lines = TalkLines(publish)
    _add(lines, "old")
    sending = lines.sending()
    lines.renew()
    _add(lines, "new")
    await sending
    assert publish.sent == []
    await lines.sending()
    assert publish.sent == ["new"]


async def test_a_new_talks_line_waits_for_the_last_talks_line_in_flight() -> None:
    publish = _Publish()
    publish.gate = asyncio.Event()
    lines = TalkLines(publish)
    _add(lines, "old")
    old = asyncio.create_task(lines.sending())
    await publish.started.wait()
    lines.renew()
    _add(lines, "new")
    new = asyncio.create_task(lines.sending())
    await asyncio.sleep(0)
    assert publish.sent == []
    publish.gate.set()
    await asyncio.gather(old, new)
    assert publish.sent == ["old", "new"]
    assert lines.reports.take() == (_report("old", "sent"), _report("new", "sent"))


async def test_sending_if_free_leaves_a_busy_session_alone() -> None:
    publish = _Publish()
    lines = TalkLines(publish)
    _add(lines, "hi")
    async with lines.outbox.holding():
        await lines.sending_if_free()
    assert publish.sent == []
    await lines.sending_if_free()
    assert publish.sent == ["hi"]
