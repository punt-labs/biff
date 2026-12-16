"""Channel events reach a Claude Code session through biffd (DES-087, daemon path).

``docs/specs/channel-check.tex`` and ``notification-mail-event.tex``: an event is a
summary, never a body; a mail event names the count unread now and is ordered by the
inbox mark; a channel check token is made by biffd and acknowledged through it.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import re
from typing import TYPE_CHECKING, cast

import pytest

from biff.client.connection import DaemonClient
from biff.client.errors import ConnectionLostError, DaemonError
from biff.client.identity import ClientIdentity
from biff.client.nudge import DaemonNotInstalledError, DaemonPortFileError
from biff.daemon.domain.channel_check_messages import CheckAck, CheckRequest
from biff.server.arrivals_snapshot import ArrivalsSnapshot
from biff.server.channel_check import ChannelCheck
from biff.server.channel_rate import RateLimit
from biff.server.daemon_channel import DaemonChannelFeed
from biff.server.mcp_link import McpLink
from biff.wire.frame_reply import ErrorCode
from biff.wire.frames import Event
from biff.wire.session_routing import SessionRouting
from tests.test_daemon.push_relay import PushRelay
from tests.test_daemon.talk_bus import TalkBus

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Mapping
    from pathlib import Path

    from tests.test_daemon.conftest import Harness

_SOON = 3.0
_QUIET = 0.4
_REPLY = "_INBOX.doctor1"


class _Sink:
    """The channel connection: records each event the emitter hands it."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, str]]] = []
        self.delay = 0.0
        self.entered = asyncio.Event()
        self.gate: asyncio.Event | None = None  # holds a send until it is set
        self.open = True

    @property
    def is_open(self) -> bool:
        return self.open

    async def send(self, content: str, meta: Mapping[str, str]) -> None:
        self.entered.set()
        if self.gate is not None:
            await self.gate.wait()
        if self.delay:
            await asyncio.sleep(self.delay)
        self.sent.append((content, dict(meta)))

    def kinds(self) -> list[str]:
        return [meta["kind"] for _, meta in self.sent]


class _Dropping:
    """A connected client whose subscription drops once it is waiting for events."""

    def __init__(self, real: DaemonClient, lives: float) -> None:
        self._real = real
        self._lives = lives

    async def request(self, method: str, **params: object) -> object:
        return await self._real.request(method, **params)  # type: ignore[arg-type]

    async def subscribe(self) -> None:
        await self._real.subscribe()

    async def next_event(self) -> Event:
        await asyncio.sleep(self._lives)
        msg = "biffd closed the connection"
        raise ConnectionLostError(msg)

    async def close(self) -> None:
        await self._real.close()


class Rig:
    def __init__(
        self,
        harness: Harness,
        bus: TalkBus,
        limit: RateLimit | None,
        stable_seconds: float = 30.0,
    ) -> None:
        self.harness = harness
        self.bus = bus
        self.sink = _Sink()
        self.link = McpLink(user="kai", cwd="/work/repo", connect=self._connect)
        self.feed = DaemonChannelFeed(
            link=self.link,
            check=ChannelCheck(),
            limit=limit,
            pacing=DaemonChannelFeed.Pacing(
                retry=0.05, stable=stable_seconds, slow=0.15
            ),
        )
        self.opens = 0
        self.refuse_first = 0
        self.drop_first = 0  # the first opens' subscriptions drop once live
        self.drop_lives = 0.0  # how long such a subscription lasts
        self.surprise_first = 0  # the first opens fail in a way nobody expects
        self.refuse_with: Exception | None = None  # every open fails with this
        self.refuse_cycle: list[Exception] = []  # or with these, in turn

    async def _connect(self, identity: ClientIdentity) -> DaemonClient:
        self.opens += 1
        if self.refuse_with is not None:
            raise self.refuse_with
        if self.refuse_cycle:
            raise self.refuse_cycle[(self.opens - 1) % len(self.refuse_cycle)]
        if self.refuse_first >= self.opens:
            msg = "biffd is down"
            raise ConnectionError(msg)
        if self.surprise_first >= self.opens:
            msg = "not a connection error"
            raise RuntimeError(msg)
        real = await DaemonClient.connect(
            run_dir=self.harness.run_dir,
            port=self.harness.daemon.port,
            identity=identity,
        )
        if self.drop_first >= self.opens:
            return cast("DaemonClient", _Dropping(real, self.drop_lives))
        return real

    async def start(self, session_id: str = "s-kai") -> None:
        self.feed.emitter.serve(self.sink)
        self.feed.emitter.initialized()
        self.feed.bind(SessionRouting(session_id))

    async def wait_for(self, check: Callable[[], bool]) -> None:
        deadline = asyncio.get_running_loop().time() + _SOON
        while not check():
            assert asyncio.get_running_loop().time() < deadline, self.sink.kinds()
            await asyncio.sleep(0.02)


@pytest.fixture
async def rig(harness: Harness, bus_relay: TalkBus) -> AsyncIterator[Rig]:
    """A rig whose rate limit is short enough for a test to see two events."""
    made = Rig(harness, bus_relay, RateLimit(per_kind=0.1))
    yield made
    await made.feed.close()


@pytest.fixture
async def limited(harness: Harness, bus_relay: TalkBus) -> AsyncIterator[Rig]:
    """A rig with the design's rate limit."""
    made = Rig(harness, bus_relay, None)
    yield made
    await made.feed.close()


@pytest.fixture
def bus_relay(harness: Harness) -> TalkBus:
    shared = TalkBus()

    def build(path: Path) -> PushRelay:
        return PushRelay(path, shared)

    harness.factory.relay_type = build
    return shared


async def _eric(rig: Rig) -> DaemonClient:
    return await rig.harness.connect("s-eric", "eric", client="mcp")


async def _tty(client: DaemonClient) -> str:
    status = cast("dict[str, dict[str, str]]", await client.request("status"))
    return status["data"]["tty_name"]


async def test_mail_reaches_the_session_as_one_summary_event(rig: Rig) -> None:
    await rig.start()
    eric = await _eric(rig)

    await eric.request("write", to="kai", message="the body must not travel")

    await rig.wait_for(lambda: "mail" in rig.sink.kinds())
    content, meta = rig.sink.sent[rig.sink.kinds().index("mail")]
    assert meta == {"kind": "mail", "count": "1"}
    assert "the body must not travel" not in content


async def test_a_second_mail_inside_the_rate_window_is_held(limited: Rig) -> None:
    await limited.start()
    eric = await _eric(limited)
    await eric.request("write", to="kai", message="one")
    await limited.wait_for(lambda: "mail" in limited.sink.kinds())

    await eric.request("write", to="kai", message="two")
    await asyncio.sleep(_QUIET)

    assert limited.sink.kinds() == ["mail"]  # held for the kind's 30 s window
    assert "mail" in limited.feed.emitter.held


async def test_mail_waiting_before_the_session_started_is_announced(rig: Rig) -> None:
    eric = await _eric(rig)
    await rig.harness.connect("s-kai", "kai", client="mcp")  # kai exists
    await eric.request("write", to="kai", message="while you were away")

    await rig.start()

    await rig.wait_for(lambda: "mail" in rig.sink.kinds())


async def test_a_wall_reaches_the_session_but_not_its_poster(rig: Rig) -> None:
    await rig.start()
    eric = await _eric(rig)

    await eric.request("wall", message="deploy freeze", duration="1h")

    await rig.wait_for(lambda: "wall" in rig.sink.kinds())
    assert rig.sink.kinds().count("wall") == 1


async def test_a_talk_invite_and_the_partners_line_reach_the_session(
    rig: Rig,
) -> None:
    await rig.start()
    tools = await rig.harness.connect("s-kai", "kai", client="mcp")  # kai's tools
    eric = await _eric(rig)
    kai_at = f"kai:{await _tty(tools)}"
    eric_at = f"eric:{await _tty(eric)}"

    await eric.request("talk", to=kai_at, message="")
    await rig.wait_for(lambda: "talk_invite" in rig.sink.kinds())

    await tools.request("talk_read")  # kai's tools read the invite
    await tools.request("talk", to=eric_at, message="")  # and accept it
    await eric.request("talk_read")  # eric learns of the accept
    await eric.request("talk", to=kai_at, message="hello")
    await rig.wait_for(lambda: "talk_message" in rig.sink.kinds())


async def test_mesg_off_holds_events_and_mesg_on_sends_them(rig: Rig) -> None:
    await rig.start()
    tools = await rig.harness.connect("s-kai", "kai", client="mcp")
    await tools.request("mesg", value="n")
    eric = await _eric(rig)

    await eric.request("write", to="kai", message="held")
    await asyncio.sleep(_QUIET)
    assert rig.sink.kinds() == []

    await tools.request("mesg", value="y")
    rig.feed.emitter.tool_called()  # what the tool call does in the server

    await rig.wait_for(lambda: "mail" in rig.sink.kinds())


async def test_a_second_client_attaches_without_disturbing_the_feed(
    rig: Rig,
) -> None:
    await rig.start()
    eric = await _eric(rig)
    await eric.request("write", to="kai", message="one")
    await rig.wait_for(lambda: "mail" in rig.sink.kinds())

    second = await rig.harness.connect("s-kai", "kai", client="mcp")
    await second.request("status")
    await eric.request("wall", message="after the second client", duration="1h")

    await rig.wait_for(lambda: "wall" in rig.sink.kinds())  # the feed still hears
    await second.close()
    await eric.request("write", to="kai", message="two")
    await rig.wait_for(lambda: rig.sink.sent[-1][1].get("count") == "2")


async def test_a_feed_that_cannot_reach_biffd_opens_again_and_announces_mail(
    rig: Rig,
) -> None:
    eric = await _eric(rig)
    await rig.harness.connect("s-kai", "kai", client="mcp")
    await eric.request("write", to="kai", message="waiting")
    rig.refuse_first = 2  # biffd is down for the first two opens

    await rig.start()

    await rig.wait_for(lambda: "mail" in rig.sink.kinds())
    assert rig.opens >= 3


async def test_a_channel_check_event_carries_biffds_token_and_the_ack_goes_through(
    rig: Rig,
) -> None:
    await rig.start()
    tools = await rig.harness.connect("s-kai", "kai", client="mcp")
    key = cast("dict[str, dict[str, str]]", await tools.request("status"))["data"][
        "session_key"
    ]
    await rig.wait_for(lambda: rig.opens >= 1)
    await asyncio.sleep(0.2)  # the subscription is up

    await rig.bus.publish(f"channel.check.{key}", CheckRequest(_REPLY).to_payload())

    await rig.wait_for(lambda: "channel_check" in rig.sink.kinds())
    content = rig.sink.sent[rig.sink.kinds().index("channel_check")][0]
    token = cast("re.Match[str]", re.search(r"token ([0-9a-f]{32})", content))[1]
    reply = cast("dict[str, str]", await tools.request("channel_ack", token=token))
    assert reply["text"] == "biff channel live."
    acks = [
        CheckAck.from_payload(payload)
        for subject, payload in rig.bus.published
        if subject == _REPLY
    ]
    assert [a.token for a in acks] == [token]


async def _check_token_sent(rig: Rig) -> tuple[DaemonClient, str]:
    """Publish one check request, wait for its frame, return the tools and token."""
    await rig.start()
    tools = await rig.harness.connect("s-kai", "kai", client="mcp")
    key = cast("dict[str, dict[str, str]]", await tools.request("status"))["data"][
        "session_key"
    ]
    await rig.wait_for(lambda: rig.opens >= 1)
    await asyncio.sleep(0.2)  # the subscription is up
    await rig.bus.publish(f"channel.check.{key}", CheckRequest(_REPLY).to_payload())
    await rig.wait_for(lambda: "channel_check" in rig.sink.kinds())
    content = rig.sink.sent[rig.sink.kinds().index("channel_check")][0]
    return tools, cast("re.Match[str]", re.search(r"token ([0-9a-f]{32})", content))[1]


def _replay(rig: Rig, token: str) -> None:
    """Hand the feed the request frame again, as biffd's at-least-once delivery may."""
    event = Event(seq=99, kind="channel_check_request", data={"token": token})
    rig.feed._take(event)  # pyright: ignore[reportPrivateUsage]
    rig.feed.poke()


async def test_a_request_frame_delivered_twice_reaches_the_sink_once(rig: Rig) -> None:
    _, token = await _check_token_sent(rig)

    _replay(rig, token)
    await asyncio.sleep(_QUIET)

    assert rig.sink.kinds().count("channel_check") == 1


async def test_a_request_replayed_after_the_ack_emits_nothing_and_acks_nothing(
    rig: Rig,
) -> None:
    tools, token = await _check_token_sent(rig)
    first = cast("dict[str, str]", await tools.request("channel_ack", token=token))
    assert first["text"] == "biff channel live."

    _replay(rig, token)
    await asyncio.sleep(_QUIET)
    again = cast("dict[str, str]", await tools.request("channel_ack", token=token))

    assert rig.sink.kinds().count("channel_check") == 1
    assert again["text"] != "biff channel live."
    acks = [p for subject, p in rig.bus.published if subject == _REPLY]
    assert len(acks) == 1


async def test_a_live_subscription_that_drops_is_opened_again_and_logged(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    rig.drop_first = 1  # biffd restarts: the first subscription dies once live
    eric = await _eric(rig)
    await rig.harness.connect("s-kai", "kai", client="mcp")

    with caplog.at_level(logging.WARNING):
        await rig.start()
        await rig.wait_for(lambda: rig.opens >= 2)
        await eric.request("write", to="kai", message="after the restart")
        await rig.wait_for(lambda: "mail" in rig.sink.kinds())

    assert "channel events from biffd stopped" in caplog.text


@pytest.mark.parametrize("code", [ErrorCode.SESSION_CONFLICT, ErrorCode.BAD_HELLO])
async def test_a_refusal_is_logged_by_its_code_not_its_words(
    rig: Rig, code: ErrorCode, caplog: pytest.LogCaptureFixture
) -> None:
    rig.refuse_with = DaemonError(
        code, "session s already belongs to private-login on another relay"
    )

    with caplog.at_level(logging.DEBUG):
        await rig.start()
        await rig.wait_for(lambda: rig.opens >= 2)

    assert code.value in caplog.text
    assert "private-login" not in caplog.text


async def test_an_error_nobody_expected_does_not_end_the_feed(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    rig.surprise_first = 1
    eric = await _eric(rig)
    await rig.harness.connect("s-kai", "kai", client="mcp")
    await eric.request("write", to="kai", message="waiting")

    with caplog.at_level(logging.WARNING):
        await rig.start()
        await rig.wait_for(lambda: "mail" in rig.sink.kinds())

    assert "not a connection error" in caplog.text


@pytest.mark.parametrize("data", [None, {}, {"token": 7}, {"token": ""}])
async def test_a_check_request_without_a_token_is_dropped_and_logged(
    rig: Rig, data: object, caplog: pytest.LogCaptureFixture
) -> None:
    event = Event(seq=1, kind="channel_check_request", data=data)  # type: ignore[arg-type]

    with caplog.at_level(logging.WARNING):
        rig.feed._take(event)  # pyright: ignore[reportPrivateUsage]

    assert "channel check request" in caplog.text
    await rig.feed.emitter.check()  # nothing is owed: nothing is sent
    assert rig.sink.sent == []


_RETRY = 0.05  # the rig's base retry delay


def _waits(caplog: pytest.LogCaptureFixture) -> list[float]:
    """Return the delay the feed chose before each reopen, in order.

    The feed logs the exact wait it is about to sleep as the last argument of its
    "opening again" warning, so the backoff is read as a value, never timed.
    """
    return [
        cast("float", record.args[-1])
        for record in caplog.records
        if record.getMessage().startswith("channel events from biffd stopped")
        and isinstance(record.args, tuple)
    ]


async def test_a_subscription_that_dies_at_once_does_not_reset_the_backoff(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    rig.drop_first = 1000  # every subscription dies the moment it is up

    with caplog.at_level(logging.WARNING):
        await rig.start()
        await rig.wait_for(lambda: len(_waits(caplog)) >= 4)

    assert _waits(caplog)[:4] == [_RETRY, _RETRY * 2, _RETRY * 4, _RETRY * 8]


async def test_a_subscription_that_stayed_up_starts_the_backoff_again(
    harness: Harness, bus_relay: TalkBus, caplog: pytest.LogCaptureFixture
) -> None:
    rig = Rig(harness, bus_relay, RateLimit(per_kind=0.1), stable_seconds=0.1)
    rig.drop_first = 1000
    rig.drop_lives = 0.3  # each lives past the stable time, then drops

    with caplog.at_level(logging.WARNING):
        await rig.start()
        await rig.wait_for(lambda: len(_waits(caplog)) >= 3)
    await rig.feed.close()

    # a loaded runner only lengthens how long a subscription lived, so each one
    # still outlasts the stable time and the wait is the base delay every time
    assert _waits(caplog)[:3] == [_RETRY, _RETRY, _RETRY]


async def test_a_new_session_with_a_lower_mark_is_announced(rig: Rig) -> None:
    await rig.start()
    first = await rig.harness.connect("s-kai", "kai", client="mcp")
    second = await rig.harness.connect("s-kai2", "kai", client="mcp")
    eric = await _eric(rig)
    first_at, second_at = f"kai:{await _tty(first)}", f"kai:{await _tty(second)}"
    for n in range(3):  # the first inbox's mark rises to 3
        await eric.request("write", to=first_at, message=f"m{n}")
        await asyncio.sleep(0.15)
    await rig.wait_for(lambda: rig.sink.sent[-1][1].get("count") == "3")
    announced = len(rig.sink.sent)

    rig.feed.bind(SessionRouting("s-kai2"))  # /clear: a session whose mark is 0
    await asyncio.sleep(0.3)
    await eric.request("write", to=second_at, message="first of the new session")

    await rig.wait_for(lambda: len(rig.sink.sent) > announced)
    assert rig.sink.sent[-1][1] == {"kind": "mail", "count": "1"}


async def test_closing_a_feed_that_already_died_logs_its_error_and_returns(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    async def dies() -> None:
        msg = "the feed fell over"
        raise RuntimeError(msg)

    task = asyncio.ensure_future(dies())
    await asyncio.sleep(0)
    rig.feed._task = task  # pyright: ignore[reportPrivateUsage]

    with caplog.at_level(logging.WARNING):
        await rig.feed.close()

    assert "the feed fell over" in caplog.text


async def test_a_cancellation_aimed_at_close_is_not_swallowed(rig: Rig) -> None:
    release = asyncio.Event()

    async def stubborn() -> None:
        try:
            await release.wait()
        except asyncio.CancelledError:
            await release.wait()  # ignores the first cancellation

    task = asyncio.ensure_future(stubborn())
    await asyncio.sleep(0)
    rig.feed._task = task  # pyright: ignore[reportPrivateUsage]
    closing = asyncio.ensure_future(rig.feed.close())
    await asyncio.sleep(0.05)

    closing.cancel()
    release.set()

    with pytest.raises(asyncio.CancelledError):
        await closing


async def test_an_invite_queued_before_the_feed_started_is_announced(rig: Rig) -> None:
    tools = await rig.harness.connect("s-kai", "kai", client="mcp")
    eric = await _eric(rig)
    await eric.request("talk", to=f"kai:{await _tty(tools)}", message="")

    await rig.start()

    await rig.wait_for(lambda: "talk_invite" in rig.sink.kinds())


async def test_a_talk_line_waiting_before_the_feed_started_is_announced(
    rig: Rig,
) -> None:
    tools = await rig.harness.connect("s-kai", "kai", client="mcp")
    eric = await _eric(rig)
    kai_at, eric_at = f"kai:{await _tty(tools)}", f"eric:{await _tty(eric)}"
    await eric.request("talk", to=kai_at, message="")
    await tools.request("talk_read")
    await tools.request("talk", to=eric_at, message="")
    await eric.request("talk_read")
    await eric.request("talk", to=kai_at, message="hello")

    await rig.start()

    await rig.wait_for(lambda: "talk_message" in rig.sink.kinds())


class _Boom(BaseException):
    """Something that is not an Exception, which the feed's retry does not catch."""


async def test_a_feed_task_that_ends_anyway_says_what_ended_it(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def dies(_self: DaemonChannelFeed, session_id: str) -> None:
        raise _Boom(session_id)

    monkeypatch.setattr(DaemonChannelFeed, "_follow", dies)

    with caplog.at_level(logging.ERROR):
        rig.feed.bind(SessionRouting("s-kai"))
        await asyncio.sleep(0.1)

    assert "channel feed ended" in caplog.text


async def test_a_queued_invite_is_announced_as_an_invite_and_not_as_a_line(
    rig: Rig,
) -> None:
    tools = await rig.harness.connect("s-kai", "kai", client="mcp")
    eric = await _eric(rig)
    await eric.request("talk", to=f"kai:{await _tty(tools)}", message="")

    await rig.start()
    await rig.wait_for(lambda: "talk_invite" in rig.sink.kinds())
    await asyncio.sleep(_QUIET)

    assert rig.sink.kinds() == ["talk_invite"]


async def test_an_invite_that_came_in_a_reconnect_gap_is_not_also_a_line(
    rig: Rig,
) -> None:
    tools = await rig.harness.connect("s-kai", "kai", client="mcp")
    eric = await _eric(rig)
    rig.refuse_first = 2  # biffd cannot be opened: the gap
    await rig.start()
    await eric.request("talk", to=f"kai:{await _tty(tools)}", message="")

    await rig.wait_for(lambda: "talk_invite" in rig.sink.kinds())
    await asyncio.sleep(_QUIET)

    assert rig.sink.kinds() == ["talk_invite"]


async def test_a_move_during_a_slow_deferred_send_does_not_carry_its_record_over(
    harness: Harness, bus_relay: TalkBus
) -> None:
    rig = Rig(harness, bus_relay, RateLimit(per_kind=0.2))
    try:
        await rig.start()
        first = await rig.harness.connect("s-kai", "kai", client="mcp")
        second = await rig.harness.connect("s-kai2", "kai", client="mcp")
        eric = await _eric(rig)
        first_at, second_at = f"kai:{await _tty(first)}", f"kai:{await _tty(second)}"
        await eric.request("write", to=first_at, message="m1")
        await rig.wait_for(lambda: "mail" in rig.sink.kinds())
        rig.sink.delay = 0.5
        rig.sink.entered.clear()
        await eric.request("write", to=first_at, message="m2")  # held, then sent slowly
        await asyncio.wait_for(rig.sink.entered.wait(), timeout=_SOON)

        rig.feed.bind(SessionRouting("s-kai2"))  # /clear, mid-send
        rig.sink.delay = 0.0
        await asyncio.sleep(0.2)
        await eric.request("write", to=second_at, message="n1")

        await rig.wait_for(lambda: rig.sink.sent[-1][1].get("count") == "1")
        await asyncio.sleep(0.8)
        assert [m.get("count") for _, m in rig.sink.sent] == ["1", "1"]
    finally:
        await rig.feed.close()


async def _errors(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]


async def test_a_refusal_is_logged_once_and_told_to_the_model_while_it_retries_slowly(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    rig.refuse_with = DaemonError(
        ErrorCode.BAD_HELLO, "this process's relay settings must equal biffd's"
    )

    with caplog.at_level(logging.WARNING):
        await rig.start()
        await rig.wait_for(lambda: rig.opens >= 3)  # it keeps trying, slowly
        await rig.wait_for(lambda: bool(rig.sink.sent))

    errors = await _errors(caplog)
    assert len(errors) == 1  # one cause, said once
    assert "biff doctor" in errors[0]
    content, meta = rig.sink.sent[0]
    # The model is told the cause and the repair, and not to poll: the read tools
    # go through the same refused connection, so a poll would be refused as well.
    assert (
        len(rig.sink.sent),
        "bad_hello" in content,
        "biff doctor" in content,
        "do not poll" in content,
        "/biff:read" in content,
    ) == (1, True, True, True, False)
    assert meta["kind"] == "notice"


@pytest.mark.parametrize(
    "failure",
    [
        DaemonNotInstalledError("biffd is not installed"),
        DaemonPortFileError("the port file is corrupt"),
    ],
)
async def test_a_biffd_that_cannot_be_found_is_logged_once_and_told_to_the_model(
    rig: Rig, failure: Exception, caplog: pytest.LogCaptureFixture
) -> None:
    rig.refuse_with = failure

    with caplog.at_level(logging.WARNING):
        await rig.start()
        await rig.wait_for(lambda: rig.opens >= 3)
        await rig.wait_for(lambda: bool(rig.sink.sent))

    errors = await _errors(caplog)
    assert (len(errors), len(rig.sink.sent)) == (1, 1)
    content = rig.sink.sent[0][0]
    assert (
        str(failure) in content,
        "biff doctor" in content,
        "/biff:read" in content,
    ) == (
        True,
        True,
        False,
    )


async def test_a_refusal_that_is_fixed_lets_the_feed_resume(rig: Rig) -> None:
    eric = await _eric(rig)
    await rig.harness.connect("s-kai", "kai", client="mcp")
    await eric.request("write", to="kai", message="waiting")
    rig.refuse_with = DaemonError(ErrorCode.BAD_HELLO, "relay settings differ")

    await rig.start()
    await rig.wait_for(lambda: rig.opens >= 2)
    rig.refuse_with = None  # biff daemon restart fixed it

    await rig.wait_for(lambda: "mail" in rig.sink.kinds())


def _notices(rig: Rig) -> list[str]:
    return [c for c, meta in rig.sink.sent if meta["kind"] == "notice"]


async def test_a_notice_the_client_could_not_take_is_sent_when_it_can(rig: Rig) -> None:
    rig.sink.open = False  # the channel connection is not open yet
    rig.refuse_with = DaemonError(ErrorCode.BAD_HELLO, "relay settings differ")

    await rig.start()
    await rig.wait_for(lambda: rig.opens >= 3)  # tried, and the notice had no taker
    assert _notices(rig) == []
    rig.sink.open = True

    await rig.wait_for(lambda: len(_notices(rig)) == 1)


async def test_a_new_conversation_with_the_same_cause_is_told_again(rig: Rig) -> None:
    rig.refuse_with = DaemonError(ErrorCode.BAD_HELLO, "relay settings differ")
    await rig.start()
    await rig.wait_for(lambda: len(_notices(rig)) == 1)

    rig.feed.bind(SessionRouting("s-after-clear"))  # /clear: a new conversation

    await rig.wait_for(lambda: len(_notices(rig)) == 2)


async def test_alternating_causes_are_each_logged_and_told_once(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    rig.refuse_cycle = [
        DaemonError(ErrorCode.BAD_HELLO, "cause one"),
        DaemonError(ErrorCode.UNSUPPORTED_VERSION, "cause two"),
    ]

    with caplog.at_level(logging.WARNING):
        await rig.start()
        await rig.wait_for(lambda: rig.opens >= 6)  # each cause came round thrice

    assert (len(await _errors(caplog)), len(_notices(rig))) == (2, 2)


async def test_a_notice_in_flight_for_the_old_conversation_does_not_silence_the_new(
    rig: Rig,
) -> None:
    rig.refuse_with = DaemonError(ErrorCode.BAD_HELLO, "relay settings differ")
    rig.sink.gate = asyncio.Event()
    await rig.start()
    await asyncio.wait_for(rig.sink.entered.wait(), timeout=3.0)  # mid-notice

    rig.sink.gate.set()  # the old notice lands, after bind() has cleared the sets...
    rig.feed.bind(SessionRouting("s-after-clear"))  # ...and before the old feed stops

    await rig.wait_for(lambda: len(_notices(rig)) == 2)


async def test_a_reply_that_cannot_be_read_does_not_end_a_healthy_subscription(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING, logger="biff.server.daemon_channel")
    real = ArrivalsSnapshot.of
    calls = itertools.count()

    def flaky(data: dict[str, object]) -> ArrivalsSnapshot:
        if next(calls) < 1:  # the first reply after the subscription starts
            msg = "an arrivals reply this client cannot read: unread is not a count"
            raise ValueError(msg)
        return real(data)

    monkeypatch.setattr(ArrivalsSnapshot, "of", staticmethod(flaky))
    await rig.start()
    eric = await _eric(rig)
    await eric.request("write", to="kai", message="one")
    await eric.request("write", to="kai", message="two")

    await rig.wait_for(lambda: "mail" in rig.sink.kinds())

    said = [r for r in caplog.records if "cannot be read" in r.getMessage()]
    assert (rig.opens, len(said)) == (1, 1)  # one subscription, one cause said once


async def test_a_notice_that_could_not_be_sent_logs_no_word_of_biffds(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    rig.refuse_with = DaemonError(
        ErrorCode.BAD_HELLO, "session s already belongs to private-login"
    )

    async def too_slow(content: str, meta: Mapping[str, str]) -> None:
        del content, meta
        msg = "the client did not take the event"
        raise TimeoutError(msg)

    monkeypatch.setattr(rig.sink, "send", too_slow)

    with caplog.at_level(logging.DEBUG):
        await rig.start()
        await rig.wait_for(lambda: rig.opens >= 3)

    assert "channel notice not sent" in caplog.text
    assert "private-login" not in caplog.text


async def test_the_notice_to_the_model_names_the_code_and_not_biffds_words(
    rig: Rig,
) -> None:
    rig.refuse_with = DaemonError(
        ErrorCode.BAD_HELLO, "session s already belongs to private-login"
    )

    await rig.start()
    await rig.wait_for(lambda: bool(_notices(rig)))

    (notice,) = _notices(rig)
    assert ("bad_hello" in notice, "private-login" in notice) == (True, False)


async def test_a_refusal_inside_a_failed_task_group_is_the_one_reported(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def passes(self: DaemonChannelFeed, client: DaemonClient) -> None:
        del self, client
        await asyncio.sleep(0)  # lets the events task start, then it fails first
        msg = "lost"
        raise ConnectionLostError(msg)

    async def events(self: DaemonChannelFeed, client: DaemonClient) -> None:
        del self, client
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            raise DaemonError(
                ErrorCode.BAD_HELLO, "session s belongs to private-login"
            ) from None

    monkeypatch.setattr(DaemonChannelFeed, "_passes", passes)
    monkeypatch.setattr(DaemonChannelFeed, "_events", events)

    with caplog.at_level(logging.WARNING):
        await rig.start()
        await rig.wait_for(lambda: bool(_notices(rig)))

    (notice,) = _notices(rig)
    assert ("bad_hello" in notice, "private-login" in caplog.text) == (
        True,
        False,
    )


async def test_a_refusal_nested_in_a_group_from_a_task_is_the_one_reported(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def passes(self: DaemonChannelFeed, client: DaemonClient) -> None:
        del self, client
        await asyncio.sleep(0)
        msg = "lost"
        raise ConnectionLostError(msg)

    async def events(self: DaemonChannelFeed, client: DaemonClient) -> None:
        del self, client
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            raise ExceptionGroup(
                "inner", [DaemonError(ErrorCode.BAD_HELLO, "belongs to private-login")]
            ) from None

    monkeypatch.setattr(DaemonChannelFeed, "_passes", passes)
    monkeypatch.setattr(DaemonChannelFeed, "_events", events)

    await rig.start()
    await rig.wait_for(lambda: bool(_notices(rig)))

    (notice,) = _notices(rig)
    assert "bad_hello" in notice


async def test_the_refusal_is_reported_when_another_daemon_error_comes_first(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def passes(self: DaemonChannelFeed, client: DaemonClient) -> None:
        del self, client
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            raise DaemonError(ErrorCode.BAD_HELLO, "belongs to private-login") from None

    async def events(self: DaemonChannelFeed, client: DaemonClient) -> None:
        del self, client
        await asyncio.sleep(0)
        raise DaemonError(ErrorCode.SESSION_CONFLICT, "a conflict")

    monkeypatch.setattr(DaemonChannelFeed, "_passes", passes)
    monkeypatch.setattr(DaemonChannelFeed, "_events", events)

    await rig.start()
    await rig.wait_for(lambda: bool(_notices(rig)))

    (notice,) = _notices(rig)
    assert "bad_hello" in notice
