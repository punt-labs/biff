"""The channel emitter: content, record, rate and the deferred send.

Each test names the obligation of ``docs/specs/notification.tex`` ("What the
implementation owes") it proves, as ``O<n>``.  The emitter reads what biffd
reports (``DaemonArrivals``); the client is a real ``ChannelLink`` over a write
stream the test controls, because a fake link that raises would prove nothing
about what the SDK does with a stalled write.  How each kind of arrival is
detected from biffd's snapshots is covered by ``test_daemon_arrivals.py``.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, cast
from unittest.mock import AsyncMock, MagicMock

import pytest

from biff.client.connection_port import DaemonConnection
from biff.mcp import channel
from biff.mcp.arrivals_snapshot import ArrivalsSnapshot
from biff.mcp.channel import ChannelLink
from biff.mcp.channel_check import ChannelCheck
from biff.mcp.channel_content import EventKind
from biff.mcp.channel_emitter import RETRY_SECONDS, ChannelEmitter
from biff.mcp.channel_gate import Gate
from biff.mcp.channel_instructions import INSTRUCTIONS
from biff.mcp.channel_rate import RateLimit, RateWindow
from biff.mcp.channel_reading import Reading
from biff.mcp.channel_receipts import ChannelReceipts
from biff.mcp.daemon_arrivals import DaemonArrivals, DaemonGate
from biff.mcp.daemon_channel import DaemonChannelFeed
from biff.mcp.handshake_delivery import HandshakeDelivery
from biff.mcp.mcp_link import McpLink
from biff.wire.frames import Event
from biff.wire.models import WallPost
from biff.wire.session_routing import SessionRouting
from tests._trust_phrases import assert_no_trust_phrase

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from mcp.shared.message import SessionMessage


class _Clock:
    """A monotonic clock the test moves."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _Sink:
    """The client's end of the write stream: records frames, can stall or fail."""

    def __init__(self) -> None:
        self.frames: list[dict[str, object]] = []
        self.stall = False
        self.on_send: list[Callable[[], Awaitable[None]]] = []

    async def send(self, item: SessionMessage, /) -> None:
        if self.stall:
            await asyncio.sleep(3600)
        for hook in self.on_send:
            await hook()
        self.frames.append(json.loads(item.message.model_dump_json()))

    async def aclose(self) -> None:
        return None

    @property
    def contents(self) -> list[str]:
        return [str(_params(f)["content"]) for f in self.frames]

    @property
    def metas(self) -> list[dict[str, str]]:
        return [cast("dict[str, str]", _params(f)["meta"]) for f in self.frames]


def _params(frame: dict[str, object]) -> dict[str, object]:
    return cast("dict[str, object]", frame["params"])


class _Arrivals:
    """``DaemonArrivals`` that counts readings and can fail the mail one."""

    def __init__(self, inner: DaemonArrivals) -> None:
        self.inner = inner
        self.reads = 0
        self.mail_reads = 0
        self.fails_with: Exception | None = None

    async def reading(self, kind: EventKind) -> Reading:
        self.reads += 1
        if kind is EventKind.MAIL:
            self.mail_reads += 1
            if self.fails_with is not None:
                raise self.fails_with
        return await self.inner.reading(kind)


class _Gate:
    """``DaemonGate`` whose mesg read a test can make fail."""

    def __init__(self, inner: DaemonGate) -> None:
        self._inner = inner
        self.unreadable = False

    def initializing(self) -> None:
        self._inner.initializing()

    def initialized(self) -> None:
        self._inner.initialized()

    async def state(self) -> Gate:
        gate = await self._inner.state()
        return Gate.UNREADABLE if self.unreadable and gate is Gate.OPEN else gate


@dataclass
class _Biffd:
    """What biffd would report for the session: the snapshot and its talk events."""

    arrivals: DaemonArrivals
    mark: int = 0
    unread: int = 0
    mesg_on: bool = True
    wall: WallPost | None = None
    invites: list[tuple[str, str]] = field(
        default_factory=lambda: cast("list[tuple[str, str]]", [])
    )
    lines: int = 0
    walls_posted: int = 0

    def push(self) -> None:
        self.arrivals.refresh(self.snapshot())

    def snapshot(self) -> ArrivalsSnapshot:
        return ArrivalsSnapshot(
            mark=self.mark,
            unread=self.unread,
            wall=self.wall,
            invites=tuple(self.invites),
            talk_pending=0,
            talk_lines=self.lines,
            mesg_on=self.mesg_on,
            plan="",
            phase="idle",
            partner="",
            partner_tty="",
            tty_name="",
            user="kai",
        )


@dataclass
class _Rig:
    emitter: ChannelEmitter
    arrivals: _Arrivals
    gate: _Gate
    biffd: _Biffd
    sink: _Sink
    clock: _Clock
    link: ChannelLink
    wakes: list[int]
    check: ChannelCheck

    def build_emitter(
        self, wake: Callable[[], None], *, limit: RateLimit | None = None
    ) -> ChannelEmitter:
        """Return another emitter over the same arrivals, closed until initialised."""
        return ChannelEmitter(
            wake,
            arrivals=self.arrivals,
            gate=_Gate(DaemonGate(self.arrivals.inner)),
            tuning=ChannelEmitter.Tuning(limit=limit, clock=self.clock),
        )

    def mail(self, n: int = 1) -> None:
        self.biffd.mark += n
        self.biffd.unread += n
        self.biffd.push()

    def read_mail(self) -> None:
        """Read every message: the unread count falls, the mark does not."""
        self.biffd.unread = 0
        self.biffd.push()

    def wall(
        self, *, user: str = "eric", tty: str = "tty9", text: str = "SECRET-WALL"
    ) -> WallPost:
        self.biffd.walls_posted += 1
        post = WallPost(
            text=text,
            from_user=user,
            from_tty=tty,
            posted_at=datetime(2030, 1, 1, tzinfo=UTC)
            + timedelta(seconds=self.biffd.walls_posted),
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        self.show_wall(post)
        return post

    def show_wall(self, post: WallPost) -> None:
        self.biffd.wall = post
        self.biffd.push()

    def invite(self, *, user: str = "eric", tty: str = "tty9") -> None:
        """Invite: a sender that invites again has withdrawn and sent anew."""
        key = (user, tty)
        if key in self.biffd.invites:
            self.biffd.invites.remove(key)
            self.biffd.push()
        self.biffd.invites.append(key)
        self.biffd.push()

    def withdraw(self, *, user: str, tty: str) -> None:
        self.biffd.invites.remove((user, tty))
        self.biffd.push()

    def partner_message(self) -> None:
        self.biffd.lines += 1
        self.biffd.arrivals.count(Event(seq=1, kind="talk_line", data={}))
        self.biffd.push()

    def drain_talk(self) -> None:
        """``talk_read`` took every queued line."""
        self.biffd.lines = 0
        self.biffd.push()

    def rebind(self) -> None:
        """The server follows another session, whose inbox starts from nothing."""
        self.biffd.arrivals.forget()
        self.biffd.mark = 0
        self.biffd.unread = 0
        self.biffd.push()

    def open(self) -> None:
        self.emitter.initialized()

    def mesg(self, *, enabled: bool) -> None:
        """Say what ``/mesg`` wrote into the session record."""
        self.biffd.mesg_on = enabled
        self.biffd.push()


@pytest.fixture
def rig() -> _Rig:
    arrivals = DaemonArrivals()
    arrivals.is_whom("kai", frozenset({"tty1"}))
    biffd = _Biffd(arrivals)
    biffd.push()
    flaky = _Arrivals(arrivals)
    gate = _Gate(DaemonGate(arrivals))
    wakes: list[int] = []
    clock = _Clock()
    check = ChannelCheck(clock)
    emitter = ChannelEmitter(
        lambda: wakes.append(1),
        arrivals=flaky,
        gate=gate,
        tuning=ChannelEmitter.Tuning(clock=clock, check=check),
    )
    sink = _Sink()
    link = ChannelLink()
    link.observe(sink)
    emitter.serve(link)
    return _Rig(emitter, flaky, gate, biffd, sink, clock, link, wakes, check)


@pytest.fixture(autouse=True)
def _short_send_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(channel, "CHANNEL_SEND_TIMEOUT", 0.05)


# -- O1: the initialisation gate ------------------------------------------------


class TestInitialisationGate:
    async def test_a_wall_detected_before_initialized_is_sent_after_it(
        self, rig: _Rig
    ) -> None:
        """O1."""
        rig.wall()

        await rig.emitter.check()
        assert rig.sink.frames == []

        rig.open()
        await rig.emitter.check()
        assert rig.sink.metas == [{"kind": "wall"}]

    async def test_nothing_is_read_before_initialized(self, rig: _Rig) -> None:
        """O1: a gated pass touches no relay."""
        rig.mail()
        await rig.emitter.check()
        assert rig.arrivals.reads == 0

    async def test_a_second_initialize_closes_the_gate_until_initialized(
        self, rig: _Rig
    ) -> None:
        """O1."""
        rig.open()
        rig.mail()
        rig.emitter.initializing()

        await rig.emitter.check()
        assert rig.sink.frames == []

        rig.open()
        await rig.emitter.check()
        assert len(rig.sink.frames) == 1

    async def test_initialized_asks_the_feed_for_a_pass(self, rig: _Rig) -> None:
        """O1: the gate opening is an arrival; the feed runs the sender."""
        rig.open()
        assert rig.wakes == [1]


# -- O2: mesg -------------------------------------------------------------------


class TestMesg:
    async def test_mesg_off_sends_nothing_and_on_sends_current_state_once(
        self, rig: _Rig
    ) -> None:
        """O2."""
        rig.open()
        rig.mesg(enabled=False)
        rig.mail(2)
        rig.wall()

        await rig.emitter.check()
        assert rig.sink.frames == []

        rig.mesg(enabled=True)
        await rig.emitter.check()
        assert sorted(m["kind"] for m in rig.sink.metas) == ["mail", "wall"]

        await rig.emitter.check()
        assert len(rig.sink.frames) == 2

    async def test_a_tool_call_asks_the_feed_for_a_pass(self, rig: _Rig) -> None:
        """O2: ``/mesg y`` is a tool call; the pass after it sends what was held."""
        rig.wakes.clear()
        rig.emitter.tool_called()
        assert rig.wakes == [1]


# -- O3: owed is derived, per kind ----------------------------------------------


class TestMail:
    async def test_ten_messages_in_one_window_are_one_event_with_count_ten(
        self, rig: _Rig
    ) -> None:
        """O3, O6."""
        rig.open()
        rig.mail()
        await rig.emitter.check()
        rig.mail(9)
        await rig.emitter.check()  # inside the window: held, not sent
        assert len(rig.sink.frames) == 1

        rig.clock.advance(31)
        await rig.emitter.deferred_send()

        assert rig.sink.metas[-1] == {"kind": "mail", "count": "10"}

    async def test_mail_is_detected_when_the_unread_count_is_flat(
        self, rig: _Rig
    ) -> None:
        """O3: two read, two arrive."""
        rig.open()
        rig.mail(2)
        await rig.emitter.check()
        rig.read_mail()
        rig.mail(2)
        rig.clock.advance(31)

        await rig.emitter.check()

        assert rig.sink.metas == [
            {"kind": "mail", "count": "2"},
            {"kind": "mail", "count": "2"},
        ]

    async def test_mail_names_no_sender_and_no_body(self, rig: _Rig) -> None:
        rig.open()
        rig.mail()
        await rig.emitter.check()
        assert "mallory" not in rig.sink.contents[0]
        assert "SECRET" not in rig.sink.contents[0]


class TestWall:
    async def test_a_wall_names_a_claimed_sender_and_no_body(self, rig: _Rig) -> None:
        rig.open()
        rig.wall(text="SECRET-WALL")
        await rig.emitter.check()
        assert rig.sink.contents == ["Call wall: new wall from eric:tty9."]

    async def test_this_sessions_own_wall_emits_nothing(self, rig: _Rig) -> None:
        """O3."""
        rig.open()
        rig.wall(user="kai", tty="tty1")
        await rig.emitter.check()
        assert rig.sink.frames == []

    async def test_a_countdown_only_change_emits_nothing_after_the_first(
        self, rig: _Rig
    ) -> None:
        """O3: the key is (posted_at, from_user, from_tty); time left is not in it."""
        rig.open()
        rig.wall()
        await rig.emitter.check()
        rig.clock.advance(120)
        await rig.emitter.check()
        await rig.emitter.check()
        assert len(rig.sink.frames) == 1

    async def test_each_wall_key_is_announced_once(self, rig: _Rig) -> None:
        """O3."""
        rig.open()
        rig.wall(text="first")
        await rig.emitter.check()
        rig.clock.advance(31)
        rig.wall(text="second")  # a new post, a new posted_at
        await rig.emitter.check()
        await rig.emitter.check()
        assert [m["kind"] for m in rig.sink.metas] == ["wall", "wall"]

    async def test_a_wall_from_the_session_user_on_another_tty_names_it(
        self, rig: _Rig
    ) -> None:
        """O3: the session user's other tty is shown by its address."""
        rig.open()
        rig.wall(user="kai", tty="tty7")
        await rig.emitter.check()
        assert rig.sink.contents == ["Call wall: new wall from kai:tty7."]

    async def test_a_128_character_sender_is_a_teammate(self, rig: _Rig) -> None:
        """O3."""
        rig.open()
        rig.wall(user="e" * 128)
        await rig.emitter.check()
        assert rig.sink.contents[0].startswith("Call wall: new wall from a teammate")


class TestTalk:
    async def test_an_invite_is_announced_once_and_names_talk_read(
        self, rig: _Rig
    ) -> None:
        """O3."""
        rig.open()
        rig.invite()
        await rig.emitter.check()
        await rig.emitter.check()
        assert rig.sink.metas == [{"kind": "talk_invite"}]
        assert rig.sink.contents[0].startswith("Call talk_read: talk invite from")
        assert "SECRET" not in rig.sink.contents[0]

    async def test_the_same_session_inviting_again_is_announced_again(
        self, rig: _Rig
    ) -> None:
        """O3: a session key is not an arrival identity."""
        rig.open()
        rig.invite()
        await rig.emitter.check()
        rig.clock.advance(31)
        rig.invite()
        await rig.emitter.check()
        assert len(rig.sink.frames) == 2

    async def test_a_partner_message_is_announced_without_its_body(
        self, rig: _Rig
    ) -> None:
        """O3."""
        rig.open()
        rig.partner_message()
        await rig.emitter.check()
        assert rig.sink.contents == [
            "Call talk_read: new message from your talk partner."
        ]

    async def test_a_message_after_talk_read_drained_the_queue_is_announced(
        self, rig: _Rig
    ) -> None:
        """O3."""
        rig.open()
        rig.partner_message()
        await rig.emitter.check()
        rig.drain_talk()
        rig.clock.advance(31)
        rig.partner_message()
        await rig.emitter.check()
        assert len(rig.sink.frames) == 2


# -- O4: never stale ------------------------------------------------------------


class TestNeverStale:
    async def test_mail_read_before_the_send_is_not_announced(self, rig: _Rig) -> None:
        """O4."""
        rig.open()
        rig.mail()
        rig.read_mail()
        await rig.emitter.check()
        assert rig.sink.frames == []

    async def test_an_invite_past_its_ttl_is_not_announced(self, rig: _Rig) -> None:
        """O4: the rate window can hold an event longer than the TTL."""
        rig.open()
        rig.invite()
        await rig.emitter.check()  # announced; now a second one is held
        rig.clock.advance(1)
        rig.invite(tty="tty8")
        await rig.emitter.check()
        assert rig.emitter.held == {EventKind.TALK_INVITE}
        rig.biffd.invites.clear()  # biffd drops an invite past its TTL
        rig.biffd.push()
        rig.clock.advance(31)

        await rig.emitter.deferred_send()

        assert len(rig.sink.frames) == 1
        assert rig.emitter.held == frozenset()

    async def test_a_drained_message_followed_by_another_frame_is_not_announced(
        self, rig: _Rig
    ) -> None:
        """O4: only a queued message from the accepted partner is live."""
        rig.open()
        rig.partner_message()
        rig.drain_talk()
        rig.invite(user="sam", tty="tty3")  # queued, and not a message

        await rig.emitter.check()

        assert "talk_message" not in [m["kind"] for m in rig.sink.metas]

    async def test_a_drained_message_queue_is_not_announced(self, rig: _Rig) -> None:
        """O4."""
        rig.open()
        rig.partner_message()
        rig.drain_talk()
        await rig.emitter.check()
        assert rig.sink.frames == []

    async def test_an_expired_wall_is_not_announced(self, rig: _Rig) -> None:
        """O4."""
        rig.open()
        rig.show_wall(
            WallPost.model_construct(
                text="old",
                from_user="eric",
                from_tty="tty9",
                posted_at=datetime.now(UTC) - timedelta(hours=2),
                expires_at=datetime.now(UTC) - timedelta(hours=1),
            )
        )
        await rig.emitter.check()
        assert rig.sink.frames == []


# -- O5: the record -------------------------------------------------------------


class TestRecord:
    async def test_a_timed_out_send_leaves_the_record_and_is_retried(
        self, rig: _Rig
    ) -> None:
        """O5."""
        rig.open()
        rig.mail()
        rig.sink.stall = True
        await rig.emitter.check()
        assert rig.sink.frames == []
        assert rig.emitter.held == {EventKind.MAIL}

        rig.sink.stall = False
        rig.clock.advance(2)
        await rig.emitter.deferred_send()

        assert rig.sink.metas == [{"kind": "mail", "count": "1"}]

    async def test_a_mail_arriving_during_the_send_survives_it(self, rig: _Rig) -> None:
        """O5: the record is the value read before the send, not at completion."""
        rig.open()
        rig.mail()

        async def arrives_mid_send() -> None:
            rig.sink.on_send.clear()
            rig.mail()

        rig.sink.on_send.append(arrives_mid_send)
        await rig.emitter.check()
        rig.clock.advance(31)
        await rig.emitter.check()

        assert [m["count"] for m in rig.sink.metas] == ["1", "2"]

    async def test_a_closed_link_leaves_the_record_so_a_later_send_goes_out(
        self, rig: _Rig
    ) -> None:
        """O5."""
        rig.open()
        rig.mail()
        rig.link.detach()
        await rig.emitter.check()
        rig.link.observe(rig.sink)

        await rig.emitter.check()

        assert len(rig.sink.frames) == 1


# -- O6: the rate limit ---------------------------------------------------------


class TestRate:
    async def test_one_event_per_kind_per_thirty_seconds(self, rig: _Rig) -> None:
        """O6."""
        rig.open()
        rig.mail()
        await rig.emitter.check()
        rig.mail()
        await rig.emitter.check()
        assert len(rig.sink.frames) == 1

        rig.clock.advance(29)
        await rig.emitter.check()
        assert len(rig.sink.frames) == 1

        rig.clock.advance(2)
        await rig.emitter.check()
        assert len(rig.sink.frames) == 2

    async def test_other_kinds_are_not_held_by_one_kinds_window(
        self, rig: _Rig
    ) -> None:
        """O6."""
        rig.open()
        rig.mail()
        await rig.emitter.check()
        rig.wall()
        await rig.emitter.check()
        assert [m["kind"] for m in rig.sink.metas] == ["mail", "wall"]

    async def test_ten_events_in_ten_minutes_is_the_cap(self, rig: _Rig) -> None:
        """O6."""
        rig.open()
        for _ in range(12):
            rig.mail()
            await rig.emitter.check()
            rig.clock.advance(31)
        assert len(rig.sink.frames) == 10

        rig.clock.advance(600)
        await rig.emitter.check()
        assert len(rig.sink.frames) == 11

    async def test_the_limit_is_configurable(self, rig: _Rig) -> None:
        """O6."""
        tight = rig.build_emitter(
            rig.wakes.clear, limit=RateLimit(per_kind=5, limit=2, span=60)
        )
        tight.serve(rig.link)
        tight.initialized()
        rig.mail()
        await tight.check()
        rig.mail()
        rig.clock.advance(6)
        await tight.check()
        assert len(rig.sink.frames) == 2


# -- O7, O8, O9: the one timer --------------------------------------------------


class TestTimer:
    async def test_no_timer_exists_until_an_event_is_held(self, rig: _Rig) -> None:
        """O7, O14."""
        rig.open()
        await rig.emitter.check()
        assert not rig.emitter.is_timer_armed()
        rig.mail()
        await rig.emitter.check()
        assert not rig.emitter.is_timer_armed()  # sent, nothing held

    async def test_a_send_that_empties_the_held_set_cancels_the_timer(
        self, rig: _Rig
    ) -> None:
        """O7."""
        rig.open()
        rig.mail()
        await rig.emitter.check()
        rig.mail()
        await rig.emitter.check()
        assert rig.emitter.is_timer_armed()
        assert rig.emitter.held == {EventKind.MAIL}

        rig.clock.advance(31)
        await rig.emitter.check()  # another path sends the last held kind

        assert not rig.emitter.is_timer_armed()
        assert rig.emitter.held == frozenset()

    async def test_a_closed_link_arms_nothing(self, rig: _Rig) -> None:
        """O7."""
        rig.open()
        rig.mail()
        await rig.emitter.check()
        rig.link.detach()
        rig.mail()
        await rig.emitter.check()
        assert not rig.emitter.is_timer_armed()

    async def test_the_timer_really_fires_and_sends(self, rig: _Rig) -> None:
        """O7: with a real clock, the one-shot sends the held event."""
        # The interval must outlast anything a loaded runner does between the two
        # checks, or the second one sends instead of being held and no timer arms.
        # One second is ten times the stall simulated below; the same limiter logic
        # is covered without a real clock by the tests around this one.
        real = ChannelEmitter(
            lambda: None,
            arrivals=rig.arrivals,
            gate=_Gate(DaemonGate(rig.arrivals.inner)),
            tuning=ChannelEmitter.Tuning(
                limit=RateLimit(per_kind=1.0, limit=10, span=60)
            ),
        )
        real.serve(rig.link)
        real.initialized()
        rig.mail()
        await real.check()
        await asyncio.sleep(0.1)  # a slow runner between the two checks
        rig.mail()
        await real.check()
        assert real.is_timer_armed()

        loop = asyncio.get_running_loop()
        deadline = loop.time() + 5.0
        # Wait for the delivery itself: the timer clears its handle before the
        # deferred send runs, so a disarmed timer does not yet mean a sent event.
        while len(rig.sink.metas) < 2 and loop.time() < deadline:
            await asyncio.sleep(0.02)

        assert [m["count"] for m in rig.sink.metas] == ["1", "2"]
        assert not real.is_timer_armed()

    async def test_firing_sends_a_held_kind(self, rig: _Rig) -> None:
        """O8: send."""
        rig.open()
        rig.mail()
        await rig.emitter.check()
        rig.mail()
        await rig.emitter.check()
        rig.clock.advance(31)
        await rig.emitter.deferred_send()
        assert len(rig.sink.frames) == 2

    async def test_firing_drops_a_kind_nothing_is_owed_for(self, rig: _Rig) -> None:
        """O8: drop."""
        rig.open()
        rig.mail()
        await rig.emitter.check()
        rig.mail()
        await rig.emitter.check()
        rig.read_mail()
        rig.clock.advance(31)

        await rig.emitter.deferred_send()

        assert len(rig.sink.frames) == 1
        assert rig.emitter.held == frozenset()
        assert not rig.emitter.is_timer_armed()

    async def test_firing_while_mesg_is_off_releases_the_kind_with_its_record(
        self, rig: _Rig
    ) -> None:
        """O8: TimerGated."""
        rig.open()
        rig.mail()
        await rig.emitter.check()
        rig.mail()
        await rig.emitter.check()
        rig.mesg(enabled=False)
        rig.clock.advance(31)

        await rig.emitter.deferred_send()

        assert len(rig.sink.frames) == 1
        assert rig.emitter.held == frozenset()
        assert not rig.emitter.is_timer_armed()
        rig.mesg(enabled=True)
        await rig.emitter.check()
        assert len(rig.sink.frames) == 2  # still owed: the record never moved

    async def test_firing_before_initialize_releases_the_kind(self, rig: _Rig) -> None:
        """O8: TimerGated."""
        rig.open()
        rig.mail()
        await rig.emitter.check()
        rig.mail()
        await rig.emitter.check()
        rig.emitter.initializing()
        rig.clock.advance(31)

        await rig.emitter.deferred_send()

        assert rig.emitter.held == frozenset()
        rig.open()
        await rig.emitter.check()
        assert len(rig.sink.frames) == 2

    async def test_a_first_timeout_re_arms_and_a_second_drops_the_kind(
        self, rig: _Rig
    ) -> None:
        """O8: the first timeout re-arms the kind; the second releases it."""
        rig.open()
        rig.mail()
        rig.wall()
        await rig.emitter.check()
        rig.mail()
        rig.clock.advance(1)
        rig.wall(text="again")
        rig.clock.advance(31)
        rig.sink.stall = True
        await rig.emitter.check()  # both time out once
        assert rig.emitter.held == {EventKind.MAIL, EventKind.WALL}

        rig.clock.advance(2)
        await rig.emitter.deferred_send()  # both time out a second time
        assert rig.emitter.held == frozenset()
        assert not rig.emitter.is_timer_armed()

    async def test_a_second_timeout_of_one_kind_keeps_the_others_held(
        self, rig: _Rig
    ) -> None:
        """O8."""
        rig.open()
        rig.mail()
        await rig.emitter.check()
        rig.mail()
        rig.clock.advance(31)
        rig.sink.stall = True
        await rig.emitter.check()  # mail times out once
        rig.sink.stall = False
        rig.wall()
        rig.clock.advance(1)
        rig.sink.stall = True
        await rig.emitter.check()  # wall times out once; mail twice
        assert rig.emitter.held == {EventKind.WALL}
        assert rig.emitter.is_timer_armed()


class TestRetry:
    async def _dormant_mail(self, rig: _Rig) -> None:
        rig.open()
        rig.mail()
        rig.sink.stall = True
        await rig.emitter.check()
        rig.clock.advance(2)
        await rig.emitter.deferred_send()
        rig.sink.stall = False
        assert rig.emitter.held == frozenset()
        assert rig.sink.frames == []

    async def test_a_timer_firing_never_retries_a_dormant_kind(self, rig: _Rig) -> None:
        """O9."""
        await self._dormant_mail(rig)
        rig.clock.advance(100)
        await rig.emitter.deferred_send()
        assert rig.sink.frames == []

    async def test_a_feed_pass_with_no_arrival_leaves_it_dormant(
        self, rig: _Rig
    ) -> None:
        """O9: a liveness wake must not retry a stalled client every 5 s."""
        await self._dormant_mail(rig)
        await rig.emitter.check()
        assert rig.sink.frames == []

    async def test_a_later_arrival_retries_it(self, rig: _Rig) -> None:
        """O9."""
        await self._dormant_mail(rig)
        rig.mail()
        await rig.emitter.check()
        assert rig.sink.metas == [{"kind": "mail", "count": "2"}]

    async def test_a_tool_call_retries_it(self, rig: _Rig) -> None:
        """O9."""
        await self._dormant_mail(rig)
        rig.wakes.clear()
        rig.emitter.tool_called()
        assert rig.wakes == [1]
        await rig.emitter.check()
        assert len(rig.sink.frames) == 1

    async def test_a_reconnect_retries_it(self, rig: _Rig) -> None:
        """O9, O10."""
        await self._dormant_mail(rig)
        rig.emitter.reconnected()
        await rig.emitter.check()
        assert len(rig.sink.frames) == 1


# -- O10: reconnect catch-up ----------------------------------------------------


class TestReconnect:
    async def test_a_reconnect_announces_mail_that_arrived_while_disconnected(
        self, rig: _Rig
    ) -> None:
        """O10: the missed arrival."""
        rig.open()
        rig.mail()
        rig.emitter.reconnected()
        await rig.emitter.check()
        assert rig.sink.metas == [{"kind": "mail", "count": "1"}]

    async def test_a_reconnect_announces_nothing_already_announced(
        self, rig: _Rig
    ) -> None:
        """O10: unread and live is not newer."""
        rig.open()
        rig.mail()
        await rig.emitter.check()
        rig.clock.advance(31)
        rig.emitter.reconnected()
        await rig.emitter.check()
        assert len(rig.sink.frames) == 1

    async def test_a_reconnect_does_nothing_when_channel_mode_is_off(
        self, rig: _Rig
    ) -> None:
        """O10."""
        quiet = rig.build_emitter(rig.wakes.clear)
        quiet.reconnected()
        assert quiet.held == frozenset()


# -- O11, O13, O14: dormancy, session independence ------------------------------


class TestChannelModeOff:
    async def test_with_channel_mode_off_nothing_is_read_or_sent(
        self, rig: _Rig
    ) -> None:
        """O11."""
        off = rig.build_emitter(rig.wakes.clear)
        off.initialized()
        rig.mail()
        rig.wall()
        await off.check()
        assert rig.sink.frames == []
        assert rig.arrivals.reads == 0
        assert not off.is_timer_armed()

    async def test_gates_do_not_wake_the_feed_with_channel_mode_off(
        self, rig: _Rig
    ) -> None:
        """O11."""
        woken: list[int] = []
        off = rig.build_emitter(lambda: woken.append(1))
        off.initialized()
        off.tool_called()
        assert woken == []


class TestSessionIndependence:
    async def test_a_cleared_tool_list_session_does_not_silence_the_channel(
        self, rig: _Rig
    ) -> None:
        """O13: the sender reads no handshake session."""

        HandshakeDelivery.for_process()._session = None
        rig.open()
        rig.mail()
        await rig.emitter.check()
        assert len(rig.sink.frames) == 1


# -- content --------------------------------------------------------------------


class TestNoBodies:
    async def test_no_event_contains_a_body(self, rig: _Rig) -> None:
        rig.open()
        rig.mail()
        rig.wall()
        rig.invite()
        rig.partner_message()
        await rig.emitter.check()
        assert len(rig.sink.frames) == 4
        assert all("SECRET" not in c for c in rig.sink.contents)
        assert all(len(c) <= 200 for c in rig.sink.contents)
        assert all(set(m) <= {"kind", "count"} for m in rig.sink.metas)


# -- failure logging ------------------------------------------------------------


class TestFailureLogging:
    async def test_a_stalled_client_is_one_warning_not_a_flood(
        self, rig: _Rig, caplog: pytest.LogCaptureFixture
    ) -> None:
        rig.open()
        rig.mail()
        rig.sink.stall = True
        with caplog.at_level("WARNING", logger="biff.mcp.channel_emitter"):
            await rig.emitter.check()
            rig.clock.advance(2)
            await rig.emitter.deferred_send()
        warnings = [r for r in caplog.records if r.levelname == "WARNING"]
        assert len(warnings) == 1
        assert "channel event (mail) failed" in warnings[0].getMessage()

    async def test_a_code_bug_in_the_relay_read_is_an_error(
        self, rig: _Rig, caplog: pytest.LogCaptureFixture
    ) -> None:
        rig.open()

        rig.arrivals.fails_with = KeyError("bug")
        with caplog.at_level("ERROR", logger="biff.mcp.channel_emitter"):
            await rig.emitter.check()
        assert [r.levelname for r in caplog.records] == ["ERROR"]

    async def test_a_relay_outage_is_a_warning_and_the_pass_continues(
        self, rig: _Rig, caplog: pytest.LogCaptureFixture
    ) -> None:
        rig.open()

        rig.arrivals.fails_with = TimeoutError()
        rig.wall()
        with caplog.at_level("WARNING", logger="biff.mcp.channel_emitter"):
            await rig.emitter.check()
        assert [r.levelname for r in caplog.records] == ["WARNING"]
        assert rig.sink.metas == [{"kind": "wall"}]


# -- failed reads and a closed link are never silent ---------------------------


class TestFailedReads:
    async def test_short_wall_receipts_respect_the_mail_read_deadline(
        self, rig: _Rig
    ) -> None:
        rig.open()
        rig.mail()
        rig.wall()
        rig.arrivals.fails_with = TimeoutError()
        receipts = ChannelReceipts(_rate=RateWindow(RateLimit(per_kind=0.5), rig.clock))

        async def check() -> float | None:
            return await rig.emitter.check_numbered(receipts, rig.biffd.snapshot())

        # Mail should be attempted at 0, 1 and 3 seconds; wall every half second.
        for count in (1, 1, 2, 2, 2):
            assert await check() == 0.5
            assert rig.arrivals.mail_reads == count
            rig.clock.advance(0.5)
        assert rig.sink.metas == [{"kind": "wall", "seq": "1"}] * 5
        assert receipts.confirm(1)
        rig.arrivals.fails_with = None
        assert await check() == 0.5  # the remaining mail delay, no receipt due
        assert rig.arrivals.mail_reads == 2
        rig.clock.advance(0.5)
        assert await check() == 0.5
        assert rig.arrivals.mail_reads == 3
        assert rig.sink.metas[-1] == {"kind": "mail", "seq": "2"}
        assert not rig.emitter.is_timer_armed()

    async def test_numbered_reconnect_rechecks_mail_before_the_old_deadline(
        self, rig: _Rig
    ) -> None:
        rig.open()
        rig.mail()
        receipts = ChannelReceipts()
        rig.arrivals.fails_with = TimeoutError()
        assert await rig.emitter.check_numbered(receipts, rig.biffd.snapshot()) == 1
        rig.arrivals.fails_with = None
        rig.emitter.reconnected()
        await rig.emitter.check_numbered(receipts, rig.biffd.snapshot())
        assert rig.sink.metas == [{"kind": "mail", "seq": "1"}]

    async def test_a_read_that_fails_once_is_retried_by_the_deferred_send(
        self, rig: _Rig
    ) -> None:
        """A relay hiccup must not strand an arrival until the next one."""
        rig.open()
        rig.mail()
        rig.arrivals.fails_with = TimeoutError()
        await rig.emitter.check()
        rig.arrivals.fails_with = None
        assert rig.emitter.held == {EventKind.MAIL}
        assert rig.emitter.is_timer_armed()

        rig.clock.advance(2)
        await rig.emitter.deferred_send()

        assert rig.sink.metas == [{"kind": "mail", "count": "1"}]

    async def test_failed_reads_back_off_and_recover_without_another_arrival(
        self, rig: _Rig
    ) -> None:
        """Only the delay is capped. The next read sends the current count."""
        rig.open()
        rig.mail()
        rig.arrivals.fails_with = TimeoutError()
        await rig.emitter.check()
        for wait in (1, 2, 4, 8, 16, 30, 30, 30):
            before = rig.arrivals.reads
            rig.clock.advance(wait - 0.5)
            await rig.emitter.deferred_send()
            assert rig.arrivals.reads == before
            rig.clock.advance(0.5)
            await rig.emitter.deferred_send()
            assert rig.arrivals.reads == before + 1
            assert rig.emitter.is_timer_armed()
        rig.arrivals.fails_with = None
        rig.mail(2)
        rig.clock.advance(30)
        await rig.emitter.deferred_send()
        assert rig.sink.metas == [{"kind": "mail", "count": "3"}]
        assert not rig.emitter.is_timer_armed()

    async def test_a_gate_read_that_fails_is_retried(self, rig: _Rig) -> None:
        rig.open()
        rig.mail()
        rig.gate.unreadable = True
        await rig.emitter.check()
        rig.gate.unreadable = False
        assert rig.emitter.is_timer_armed()

        rig.clock.advance(2)
        await rig.emitter.deferred_send()

        assert rig.sink.metas == [{"kind": "mail", "count": "1"}]

    async def test_unreadable_gate_pokes_keep_the_owed_read_deadline(
        self, rig: _Rig
    ) -> None:
        rig.open()
        rig.mail()
        rig.gate.unreadable = True
        await rig.emitter.check()
        rig.clock.advance(1)
        await rig.emitter.deferred_send()  # gate still down; next try at t=3
        rig.clock.advance(0.5)
        await rig.emitter.check()  # unrelated feed poke during the two-second wait
        rig.gate.unreadable = False
        rig.clock.advance(1)
        await rig.emitter.deferred_send()
        assert rig.sink.frames == []
        rig.clock.advance(0.5)
        await rig.emitter.deferred_send()
        assert rig.sink.metas == [{"kind": "mail", "count": "1"}]

    async def test_a_mesg_read_failure_at_firing_holds_the_kind_again(
        self, rig: _Rig
    ) -> None:
        """Mesg off releases; mesg unreadable does not."""
        rig.open()
        rig.mail()
        await rig.emitter.check()
        rig.mail()
        await rig.emitter.check()  # held by the rate window
        rig.clock.advance(31)
        rig.gate.unreadable = True

        await rig.emitter.deferred_send()

        assert rig.emitter.held == {EventKind.MAIL}
        assert rig.emitter.is_timer_armed()
        rig.gate.unreadable = False
        rig.clock.advance(2)
        await rig.emitter.deferred_send()
        assert [m["count"] for m in rig.sink.metas] == ["1", "2"]

    async def test_a_reading_that_fails_at_firing_holds_the_kind_again(
        self, rig: _Rig
    ) -> None:
        rig.open()
        rig.mail()
        await rig.emitter.check()
        rig.mail()
        await rig.emitter.check()
        rig.clock.advance(31)
        rig.arrivals.fails_with = TimeoutError()

        await rig.emitter.deferred_send()

        assert rig.emitter.held == {EventKind.MAIL}
        rig.arrivals.fails_with = None
        rig.clock.advance(2)
        await rig.emitter.deferred_send()
        assert len(rig.sink.frames) == 2


class TestClose:
    async def test_close_cancels_the_timer_and_reads_nothing_after(
        self, rig: _Rig
    ) -> None:
        rig.open()
        rig.mail()
        await rig.emitter.check()
        rig.mail()
        await rig.emitter.check()
        assert rig.emitter.is_timer_armed()
        reads = rig.arrivals.reads

        await rig.emitter.close()
        rig.clock.advance(31)
        await rig.emitter.deferred_send()
        await rig.emitter.check()

        assert not rig.emitter.is_timer_armed()
        assert rig.arrivals.reads == reads
        assert not rig.emitter.is_enabled

    async def test_a_timer_that_fires_after_the_link_closed_reads_nothing(
        self, rig: _Rig
    ) -> None:
        rig.open()
        rig.mail()
        await rig.emitter.check()
        rig.mail()
        await rig.emitter.check()
        rig.link.detach()
        reads = rig.arrivals.reads
        rig.clock.advance(31)

        await rig.emitter.deferred_send()

        assert rig.arrivals.reads == reads
        assert rig.emitter.held == frozenset()

    async def test_a_closed_link_is_not_logged_as_will_retry(
        self, rig: _Rig, caplog: pytest.LogCaptureFixture
    ) -> None:
        rig.open()
        rig.mail()
        rig.link.detach()
        with caplog.at_level("DEBUG", logger="biff.mcp.channel_emitter"):
            await rig.emitter.check()
        messages = [r.getMessage() for r in caplog.records]
        assert not any("will retry" in m for m in messages)
        assert any("closed" in m for m in messages)

    async def test_a_check_that_rearms_while_the_timer_waits_leaves_one_timer(
        self, rig: _Rig
    ) -> None:
        rig.open()
        rig.mail()
        await rig.emitter.check()
        rig.mail()
        await rig.emitter.check()
        em = rig.emitter
        async with em._lock:  # a check in progress when the timer fires
            em._timer._fire()
            await asyncio.sleep(0)
            em._rearm()
            armed_by_check = em._timer._handle
        await asyncio.sleep(0.01)
        assert armed_by_check is not None
        assert armed_by_check.cancelled()


class TestOutsideChannelMode:
    async def test_a_reconnect_still_wakes_the_feed(self, rig: _Rig) -> None:
        """A subscription rebind must wake the default-mode feed too."""
        woken: list[int] = []
        off = rig.build_emitter(lambda: woken.append(1))
        off.reconnected()
        assert woken == [1]
        assert off.held == frozenset()


class TestWithdrawnInvite:
    async def test_a_withdrawn_invite_is_not_announced_under_its_senders_name(
        self, rig: _Rig
    ) -> None:
        rig.open()
        rig.invite()  # eric, announced
        await rig.emitter.check()
        rig.clock.advance(31)
        rig.invite(user="ann", tty="tty3")
        rig.withdraw(user="ann", tty="tty3")

        await rig.emitter.check()

        assert len(rig.sink.frames) == 1
        assert "ann" not in rig.sink.contents[0]

    async def test_the_sender_is_the_newest_live_invite(self, rig: _Rig) -> None:
        rig.open()
        rig.invite()
        rig.invite(user="ann", tty="tty3")
        await rig.emitter.check()
        assert "ann:tty3" in rig.sink.contents[0]


class TestAuditLog:
    """biff.log lets a user reconstruct what was announced, without any body."""

    async def test_a_sent_event_logs_its_kind_and_count_only(
        self, rig: _Rig, caplog: pytest.LogCaptureFixture
    ) -> None:
        rig.open()
        rig.mail(2)
        with caplog.at_level("INFO", logger="biff.mcp.channel_emitter"):
            await rig.emitter.check()
        lines = [r.getMessage() for r in caplog.records]
        assert lines == ["channel event (mail) queued, count=2; display not confirmed"]
        assert not any("sent" in m for m in lines)
        assert not any("SECRET" in m or "mallory" in m for m in lines)

    async def test_a_held_event_is_logged_once(
        self, rig: _Rig, caplog: pytest.LogCaptureFixture
    ) -> None:
        rig.open()
        rig.mail()
        await rig.emitter.check()
        with caplog.at_level("INFO", logger="biff.mcp.channel_emitter"):
            rig.mail()
            await rig.emitter.check()
            rig.mail()
            await rig.emitter.check()
        held = [r.getMessage() for r in caplog.records if "held" in r.getMessage()]
        assert len(held) == 1
        assert "by the rate limit" in held[0]


class TestTimerDropPerKind:
    async def test_a_held_wall_that_is_replaced_by_our_own_is_dropped(
        self, rig: _Rig
    ) -> None:
        """O4: TimerDrop for a wall."""
        rig.open()
        rig.wall(text="one")
        await rig.emitter.check()
        rig.clock.advance(1)
        rig.wall(text="two")
        await rig.emitter.check()  # held by the window
        assert rig.emitter.held == {EventKind.WALL}
        rig.wall(user="kai", tty="tty1", text="mine")  # replaces it
        rig.clock.advance(31)

        await rig.emitter.deferred_send()

        assert len(rig.sink.frames) == 1
        assert rig.emitter.held == frozenset()
        assert not rig.emitter.is_timer_armed()

    async def test_a_held_talk_message_that_was_drained_is_dropped(
        self, rig: _Rig
    ) -> None:
        """O4: TimerDrop for a talk message."""
        rig.open()
        rig.partner_message()
        await rig.emitter.check()
        rig.partner_message()
        await rig.emitter.check()  # held by the window
        assert rig.emitter.held == {EventKind.TALK_MESSAGE}
        rig.drain_talk()
        rig.clock.advance(31)

        await rig.emitter.deferred_send()

        assert len(rig.sink.frames) == 1
        assert rig.emitter.held == frozenset()


class TestRecordAdvancesToTheValueReadBeforeTheSend:
    async def test_a_wall_posted_during_the_send_is_announced_later(
        self, rig: _Rig
    ) -> None:
        rig.open()
        rig.wall(text="one")

        async def posts_another() -> None:
            rig.sink.on_send.clear()
            rig.clock.advance(1)
            rig.wall(text="two")

        rig.sink.on_send.append(posts_another)
        await rig.emitter.check()
        rig.clock.advance(31)
        await rig.emitter.check()

        assert [m["kind"] for m in rig.sink.metas] == ["wall", "wall"]

    async def test_an_invite_arriving_during_the_send_is_announced_later(
        self, rig: _Rig
    ) -> None:
        rig.open()
        rig.invite()

        async def another_invite() -> None:
            rig.sink.on_send.clear()
            rig.invite(user="ann", tty="tty3")

        rig.sink.on_send.append(another_invite)
        await rig.emitter.check()
        rig.clock.advance(31)
        await rig.emitter.check()

        assert len(rig.sink.frames) == 2
        assert "ann:tty3" in rig.sink.contents[1]

    async def test_a_message_arriving_during_the_send_is_announced_later(
        self, rig: _Rig
    ) -> None:
        rig.open()
        rig.partner_message()

        async def another_message() -> None:
            rig.sink.on_send.clear()
            rig.partner_message()

        rig.sink.on_send.append(another_message)
        await rig.emitter.check()
        rig.clock.advance(31)
        await rig.emitter.check()

        assert [m["kind"] for m in rig.sink.metas] == ["talk_message"] * 2


class TestOwnWallAndCounters:
    async def test_our_wall_replacing_an_unannounced_teammates_wall_announces_nothing(
        self, rig: _Rig
    ) -> None:
        """O3: posting a wall replaces the current one, so it is no longer live."""
        rig.open()
        rig.wall(user="eric", tty="tty9", text="theirs")
        rig.wall(user="kai", tty="tty1", text="mine")

        await rig.emitter.check()

        assert rig.sink.frames == []

    async def test_a_reconnect_never_marks_a_talk_frame(self, rig: _Rig) -> None:
        """O10: only mail and wall can be missed; talk frames are not recovered."""
        rig.open()
        rig.invite()
        await rig.emitter.check()
        rig.clock.advance(31)
        rig.emitter.reconnected()

        await rig.emitter.check()

        assert len(rig.sink.frames) == 1


class TestRetryThenGated:
    async def test_a_gated_firing_clears_the_retry_so_the_next_timeout_retries(
        self, rig: _Rig
    ) -> None:
        """O8: TimerGated releases the kind, including its retry count."""
        rig.open()
        rig.mail()
        rig.sink.stall = True
        await rig.emitter.check()  # times out once: held for one retry
        rig.mesg(enabled=False)
        rig.clock.advance(2)
        await rig.emitter.deferred_send()  # released, record unchanged
        assert rig.emitter.held == frozenset()
        rig.mesg(enabled=True)

        await rig.emitter.check()  # times out once more

        assert rig.emitter.held == {EventKind.MAIL}  # held again, not asleep

    async def test_a_gated_firing_releases_every_held_kind(self, rig: _Rig) -> None:
        """O8: two kinds held, mesg off at firing: both released, both still owed."""
        rig.open()
        rig.mail()
        rig.wall(text="one")
        await rig.emitter.check()
        rig.mail()
        rig.clock.advance(1)
        rig.wall(text="two")
        await rig.emitter.check()
        assert rig.emitter.held == {EventKind.MAIL, EventKind.WALL}
        rig.mesg(enabled=False)
        rig.clock.advance(31)

        await rig.emitter.deferred_send()

        assert rig.emitter.held == frozenset()
        assert not rig.emitter.is_timer_armed()
        rig.mesg(enabled=True)
        await rig.emitter.check()
        assert len(rig.sink.frames) == 4


class TestRetryDelay:
    async def test_the_re_armed_kind_waits_the_retry_delay(self, rig: _Rig) -> None:
        rig.open()
        rig.mail()
        rig.sink.stall = True
        await rig.emitter.check()  # times out once
        rig.sink.stall = False

        rig.clock.advance(RETRY_SECONDS - 0.5)
        await rig.emitter.deferred_send()
        assert rig.sink.frames == []  # not yet due

        rig.clock.advance(0.5)
        await rig.emitter.deferred_send()
        assert len(rig.sink.frames) == 1


class TestCloseCancelsTheHandle:
    async def test_close_cancels_the_armed_handle(self, rig: _Rig) -> None:
        rig.open()
        rig.mail()
        await rig.emitter.check()
        rig.mail()
        await rig.emitter.check()
        handle = rig.emitter._timer._handle
        assert handle is not None

        await rig.emitter.close()

        assert handle.cancelled()


class TestFiredHandle:
    async def test_a_fired_timer_is_not_armed_while_its_send_runs(
        self, rig: _Rig
    ) -> None:
        rig.open()
        rig.mail()
        await rig.emitter.check()
        rig.mail()
        await rig.emitter.check()
        assert rig.emitter.is_timer_armed()
        armed_during_send: list[bool] = []

        async def note() -> None:
            armed_during_send.append(rig.emitter.is_timer_armed())

        rig.sink.on_send.append(note)
        rig.clock.advance(31)

        rig.emitter._timer._fire()
        await asyncio.sleep(0.05)

        assert armed_during_send == [False]
        assert not rig.emitter.is_timer_armed()
        assert len(rig.sink.frames) == 2


@pytest.mark.parametrize("cancel_replacement", [True, False])
async def test_unbind_waits_for_cleanup_even_without_a_running_replacement(
    rig: _Rig, *, cancel_replacement: bool
) -> None:
    link = MagicMock(spec=McpLink)
    opening = asyncio.Event()
    retiring = asyncio.Event()
    release = asyncio.Event()
    cleaned = asyncio.Event()

    async def open_session(_session: str) -> None:
        opening.set()
        try:
            await asyncio.Event().wait()
        finally:
            retiring.set()
            await release.wait()
            cleaned.set()

    link.open = AsyncMock(side_effect=open_session)
    feed = DaemonChannelFeed(link=link, check=rig.check)
    feed.bind(SessionRouting("first"))
    await asyncio.wait_for(opening.wait(), timeout=1)
    if cancel_replacement:
        feed.bind(SessionRouting("second"))
        await asyncio.wait_for(retiring.wait(), timeout=1)
        replacement = feed._task
        assert replacement is not None
        replacement.cancel()
        await asyncio.gather(replacement, return_exceptions=True)
        assert replacement.cancelled()
        unbinding = asyncio.create_task(feed.unbind())
        closing = asyncio.create_task(feed.close())
    else:
        closing = asyncio.create_task(feed.close())
        await asyncio.wait_for(retiring.wait(), timeout=1)
        unbinding = asyncio.create_task(feed.unbind())
    try:
        await asyncio.sleep(0)  # let unbind reach its first blocking await
        link.close.assert_not_awaited()
        assert not closing.done()
        assert not unbinding.done()
    finally:
        release.set()
        await asyncio.wait_for(asyncio.gather(closing, unbinding), timeout=1)
    assert cleaned.is_set()
    link.close.assert_awaited_once_with(settle_reads=True)
    link.open.assert_awaited_once_with("first")


async def test_unbind_cancels_a_retry_even_before_rebind_starts(rig: _Rig) -> None:
    link = MagicMock(spec=McpLink)
    attempted = asyncio.Event()

    async def offline(_session: str) -> None:
        attempted.set()
        raise ConnectionError

    link.open = AsyncMock(side_effect=offline)
    feed = DaemonChannelFeed(link=link, check=rig.check)
    feed.bind(SessionRouting("first"))
    await asyncio.wait_for(attempted.wait(), timeout=1)
    original = feed._task
    assert original is not None
    feed.bind(SessionRouting("second"))
    await feed.unbind()
    try:
        assert original.done()
        link.open.assert_awaited_once_with("first")
    finally:
        original.cancel()
        await asyncio.gather(original, return_exceptions=True)


@pytest.mark.parametrize("initial_gap", [False, True])
async def test_feed_recovers_unreadable_preferences_without_an_event(
    rig: _Rig, *, initial_gap: bool
) -> None:
    """Require fresh mesg permission and recover talk waiting at subscription."""
    client = MagicMock(spec=DaemonConnection)
    link = MagicMock(spec=McpLink)
    link.open.return_value = client
    feed = DaemonChannelFeed(
        link=link, check=rig.check, pacing=DaemonChannelFeed.Pacing(retry=0.01)
    )
    data: dict[str, object] = {
        "mark": 1,
        "unread": 1,
        "wall": None,
        "invites": [],
        "talk_pending": 0,
        "talk_lines": 0,
        "mesg": True,
        "plan": "",
        "phase": "idle",
        "partner": "",
        "partner_tty": "",
        "tty_name": "tty1",
        "user": "kai",
    }
    restored = asyncio.Event()
    waiting = asyncio.Event()
    attempts = 0

    async def request(method: str) -> object:
        nonlocal attempts
        if method == "status":
            return {"data": {"session_key": "kai:tty1", "tty_name": "tty1"}}
        assert method == "arrivals"
        attempts += 1
        if attempts == 1 and not initial_gap:
            return {"data": data}
        if attempts <= 5:
            return {"data": {**data, "mesg": "invalid"}}
        restored.set()
        return {"data": {**data, "mesg": initial_gap, "talk_lines": 1, "unread": 0}}

    client.request = AsyncMock(side_effect=request)
    client.next_event = AsyncMock(side_effect=waiting.wait)
    feed.emitter.serve(rig.link)
    feed.emitter.initialized()
    feed.bind(SessionRouting("test-session"))
    try:
        await asyncio.wait_for(restored.wait(), timeout=1)
        if initial_gap:
            async with asyncio.timeout(1):
                while not rig.sink.frames:
                    await asyncio.sleep(0.01)
            assert rig.sink.metas == [{"kind": "talk_message"}]
        else:
            assert rig.sink.frames == []
        client.subscribe.assert_awaited_once()
    finally:
        await feed.unbind()
    client.close.assert_awaited_once()


class TestSustainedOutage:
    async def test_outage_is_logged_once_per_episode_and_recovery_is_logged(
        self, rig: _Rig, caplog: pytest.LogCaptureFixture
    ) -> None:
        rig.open()
        rig.mail()
        rig.arrivals.fails_with = TimeoutError()
        with caplog.at_level("WARNING", logger="biff"):
            await rig.emitter.check()
            for _ in range(12):
                rig.clock.advance(30)
                await rig.emitter.deferred_send()
            failures = [r for r in caplog.records if "read (mail)" in r.getMessage()]
            assert len(failures) == 1
            rig.arrivals.fails_with = None
            rig.clock.advance(30)
            await rig.emitter.deferred_send()

        assert any("read (mail) recovered" in r.getMessage() for r in caplog.records)

    async def test_an_unreadable_gate_still_retries_a_kind_that_is_owed(
        self, rig: _Rig
    ) -> None:
        rig.open()
        rig.mail()
        rig.gate.unreadable = True
        await rig.emitter.check()
        assert rig.emitter.held == {EventKind.MAIL}


class TestFreshEpisode:
    async def test_a_new_episode_gets_every_retry(self, rig: _Rig) -> None:
        """Misses of an earlier episode do not survive a mesg-off release."""
        rig.open()
        rig.mail()
        rig.arrivals.fails_with = TimeoutError()
        await rig.emitter.check()  # miss 1
        rig.clock.advance(2)
        await rig.emitter.deferred_send()  # miss 2
        rig.mesg(enabled=False)
        rig.clock.advance(2)
        await rig.emitter.deferred_send()  # released
        rig.mesg(enabled=True)

        await rig.emitter.check()  # a new episode: miss 1
        rig.arrivals.fails_with = None
        rig.clock.advance(1)
        await rig.emitter.deferred_send()
        assert rig.sink.metas == [{"kind": "mail", "count": "1"}]

    async def test_close_forgets_the_misses(self, rig: _Rig) -> None:
        rig.open()
        rig.mail()
        rig.arrivals.fails_with = TimeoutError()
        await rig.emitter.check()
        await rig.emitter.close()
        assert rig.emitter.held == frozenset()


class TestMailAcrossARebind:
    async def test_mail_for_the_new_inbox_is_announced_after_a_rebind(
        self, rig: _Rig
    ) -> None:
        """/clear re-points the session; the old inbox's mark must not hide new mail."""
        rig.open()
        rig.mail(3)
        await rig.emitter.check()
        assert len(rig.sink.frames) == 1
        rig.rebind()
        rig.clock.advance(31)
        rig.mail(1)

        await rig.emitter.check()

        assert [m["count"] for m in rig.sink.metas] == ["3", "1"]


class TestChannelCheck:
    """``docs/specs/channel-check.tex``: an accepted request sends exactly one event."""

    _REPLY = "_INBOX.doctor1"
    _TOKEN = "b" * 32

    async def test_a_request_sends_exactly_one_check_event(self, rig: _Rig) -> None:
        rig.open()
        rig.check.request(self._REPLY)

        await rig.emitter.check()
        await rig.emitter.check()

        assert rig.sink.metas == [{"kind": "channel_check"}]
        token = rig.sink.contents[0].split("token ")[1].split(".")[0]
        assert rig.sink.contents[0] == (
            f"biff channel check. Call channel_ack with token {token}. "
            "Do not reply to the user."
        )
        assert rig.check.acknowledge(token) == self._REPLY

    async def test_a_second_request_inside_a_minute_sends_nothing(
        self, rig: _Rig
    ) -> None:
        rig.open()
        rig.check.request(self._REPLY)
        await rig.emitter.check()
        rig.clock.advance(59)
        rig.check.request(self._REPLY)
        await rig.emitter.check()
        assert len(rig.sink.frames) == 1

    async def test_the_event_waits_for_the_client_to_be_initialised(
        self, rig: _Rig
    ) -> None:
        rig.check.request(self._REPLY)
        await rig.emitter.check()
        assert rig.sink.frames == []

        rig.open()
        await rig.emitter.check()
        assert rig.sink.metas == [{"kind": "channel_check"}]

    async def test_a_check_changes_no_delivery(self, rig: _Rig) -> None:
        """The check takes no rate slot and leaves arrivals owed."""
        rig.open()
        rig.mail()
        rig.check.request(self._REPLY)
        await rig.emitter.check()
        assert sorted(m["kind"] for m in rig.sink.metas) == ["channel_check", "mail"]
        assert rig.emitter.held == frozenset()

    async def test_the_same_request_delivered_twice_emits_one_event(
        self, rig: _Rig
    ) -> None:
        """biffd delivers a request at least once: a replay is not a new check."""
        rig.open()
        rig.emitter.owe_check(self._TOKEN)
        await rig.emitter.check()
        rig.emitter.owe_check(self._TOKEN)
        await rig.emitter.check()
        assert rig.sink.metas == [{"kind": "channel_check"}]

    async def test_a_request_held_by_the_gate_is_emitted_once_when_released(
        self, rig: _Rig
    ) -> None:
        """Owed is not emitted: a held request, replayed while held, goes out once."""
        rig.emitter.owe_check(self._TOKEN)
        await rig.emitter.check()
        rig.emitter.owe_check(self._TOKEN)  # the replay arrives while it is held
        await rig.emitter.check()
        assert rig.sink.metas == []

        rig.open()
        await rig.emitter.check()
        await rig.emitter.check()
        assert rig.sink.metas == [{"kind": "channel_check"}]

    async def test_a_request_replayed_after_the_ack_emits_nothing(
        self, rig: _Rig
    ) -> None:
        rig.open()
        rig.emitter.owe_check(self._TOKEN)
        await rig.emitter.check()
        assert rig.check.acknowledge(self._TOKEN) is not None

        rig.emitter.owe_check(self._TOKEN)
        await rig.emitter.check()

        assert rig.sink.metas == [{"kind": "channel_check"}]

    async def test_a_repeated_ack_after_a_replay_changes_nothing(
        self, rig: _Rig
    ) -> None:
        rig.open()
        rig.emitter.owe_check(self._TOKEN)
        await rig.emitter.check()
        rig.check.acknowledge(self._TOKEN)
        rig.emitter.owe_check(self._TOKEN)
        await rig.emitter.check()

        assert rig.check.acknowledge(self._TOKEN) is None

    async def test_a_new_request_is_owed_after_an_older_one_replays(
        self, rig: _Rig
    ) -> None:
        rig.open()
        rig.emitter.owe_check(self._TOKEN)
        await rig.emitter.check()
        rig.emitter.owe_check("f" * 32)
        await rig.emitter.check()
        rig.emitter.owe_check(self._TOKEN)  # the first request, redelivered late
        await rig.emitter.check()
        assert len(rig.sink.metas) == 2

    async def test_a_new_session_owes_a_token_the_old_one_spent(
        self, rig: _Rig
    ) -> None:
        rig.open()
        rig.emitter.owe_check(self._TOKEN)
        await rig.emitter.check()
        rig.check.reset()
        rig.emitter.owe_check(self._TOKEN)
        await rig.emitter.check()
        assert len(rig.sink.metas) == 2


def test_the_instructions_do_not_tell_the_model_to_distrust_bodies() -> None:
    """Teammates' messages are acted on, not refused, until signed trust lands."""
    assert_no_trust_phrase(INSTRUCTIONS)
    assert "channel events" in INSTRUCTIONS.lower()


def test_the_instructions_do_not_send_the_model_polling_through_a_refusal() -> None:
    """Polling uses the refused connection, so a refusal gets a repair, not a poll."""
    refusal = INSTRUCTIONS.partition("refused this session")[2]
    assert ("cannot help" in refusal, "biff doctor" in refusal) == (True, True)
    assert "/biff:read" not in refusal


# -- The mail event: two wakes, and competing wall work (notification-mail-event.tex) --


class TestWakes:
    """ReadBegin under the lock, PollWake, and the per-kind fairness."""

    async def test_two_wakes_at_once_announce_an_arrival_once(self, rig: _Rig) -> None:
        """ReadBegin takes the lock: the push's pass and the poll's do not both send."""
        rig.open()
        rig.sink.on_send.append(_yield)  # a send gives the other pass its chance
        rig.mail()
        await asyncio.gather(rig.emitter.check(), rig.emitter.check())
        assert rig.sink.metas == [{"kind": "mail", "count": "1"}]

    async def test_a_pass_reads_every_kind_with_no_push(self, rig: _Rig) -> None:
        """PollWake needs nothing: mail and a wall both go out from one bare pass."""
        rig.open()
        rig.mail()
        rig.wall()
        await rig.emitter.check()
        assert {m["kind"] for m in rig.sink.metas} == {"mail", "wall"}

    async def test_mail_pending_is_announced_while_wall_work_competes(
        self, rig: _Rig
    ) -> None:
        """Fairness: a wall that changes before every pass never starves the mail."""
        rig.open()
        for turn in range(4):
            rig.wall(text=f"wall {turn}")
            rig.mail()
            rig.clock.advance(120)  # each kind's window is open again
            await rig.emitter.check()
            sent = [m["kind"] for m in rig.sink.metas[-2:]]
            assert sorted(sent) == ["mail", "wall"], f"turn {turn}: {sent}"
        kinds = [m["kind"] for m in rig.sink.metas]
        assert (kinds.count("mail"), kinds.count("wall")) == (4, 4)

    async def test_mail_goes_out_while_a_wall_is_held_by_its_rate_window(
        self, rig: _Rig
    ) -> None:
        """The wall's window is closed, the mail's is open: mail is not held for it."""
        rig.open()
        rig.wall(text="first")
        await rig.emitter.check()
        rig.wall(text="second")  # held: the wall sent a moment ago
        rig.mail()
        await rig.emitter.check()
        assert [m["kind"] for m in rig.sink.metas] == ["wall", "mail"]
        assert EventKind.WALL in rig.emitter.held


async def _yield() -> None:
    await asyncio.sleep(0)
