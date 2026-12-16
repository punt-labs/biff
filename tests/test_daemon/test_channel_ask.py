"""``biff doctor`` asks a session to prove its channel through biffd.

The doctor holds no relay for the check itself: ``DaemonAsk`` sends the
daemon's ``channel_check`` method and reads whether the session acknowledged.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast

import pytest

from biff.client.connection import DaemonClient
from biff.client.errors import DaemonUnreachableError
from biff.plugins.claude_code.channel_check_ask import (
    CheckNotSentError,
    DaemonAsk,
    SessionsNotListedError,
)
from biff.plugins.claude_code.channel_check_report import ChannelCheckReport
from tests._unused import unused
from tests.test_daemon.push_relay import PushRelay
from tests.test_daemon.talk_bus import TalkBus

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

    from pydantic import JsonValue

    from biff.wire.frames import Event
    from tests.test_daemon.conftest import Harness

_SOON = 2.0


@pytest.fixture
async def bus(harness: Harness, tmp_path: Path) -> AsyncIterator[TalkBus]:
    unused(tmp_path)
    shared = TalkBus()

    def build(path: Path) -> PushRelay:
        return PushRelay(path, shared)

    harness.factory.relay_type = build
    yield shared


def _ask(harness: Harness, repo: Path, request_timeout: float = 5.0) -> DaemonAsk:
    return DaemonAsk(
        user="kai",
        run_dir=harness.run_dir,
        nudge=lambda: harness.daemon.port,
        cwd=str(repo),
        request_timeout=request_timeout,
    )


async def _session(
    harness: Harness, bus: TalkBus, cwd: str = "/work/repo"
) -> tuple[DaemonClient, str]:
    client = await harness.connect("s-kai", "kai", client="mcp", cwd=cwd)
    status = cast("dict[str, dict[str, str]]", await client.request("status"))
    key = status["data"]["session_key"]
    await client.subscribe()
    await asyncio.wait_for(client.next_event(), _SOON)  # the unread summary
    await bus.flush()
    return client, key


def _token(event: Event) -> str:
    assert event.kind == "channel_check_request"
    return cast("dict[str, str]", event.data)["token"]


async def test_a_session_that_acknowledges_is_confirmed(
    harness: Harness, bus: TalkBus, repo: Path
) -> None:
    kai, key = await _session(harness, bus)
    asked = asyncio.ensure_future(_ask(harness, repo).confirmed(key, 5))
    token = _token(await asyncio.wait_for(kai.next_event(), _SOON))
    await kai.request("channel_ack", token=token)
    assert await asked is True


async def test_a_session_that_stays_silent_is_not_confirmed(
    harness: Harness, bus: TalkBus, repo: Path
) -> None:
    _, key = await _session(harness, bus)
    assert await _ask(harness, repo).confirmed(key, 0) is False


async def test_the_ask_outwaits_an_ordinary_request_timeout(
    harness: Harness, bus: TalkBus, repo: Path
) -> None:
    """An ordinary request here gives up at 0.2 s; the acknowledgement takes 0.35 s."""
    kai, key = await _session(harness, bus)
    asked = asyncio.ensure_future(_ask(harness, repo, 0.2).confirmed(key, 5))
    token = _token(await asyncio.wait_for(kai.next_event(), _SOON))
    await asyncio.sleep(0.35)
    await kai.request("channel_ack", token=token)
    assert await asked is True


async def test_a_local_relay_is_a_check_that_was_not_sent(
    harness: Harness, repo: Path
) -> None:
    with pytest.raises(CheckNotSentError, match="NATS"):
        await _ask(harness, repo).confirmed("kai:abc", 0)


async def test_a_daemon_that_cannot_list_is_sessions_that_were_not_listed(
    harness: Harness, repo: Path
) -> None:
    def down() -> int:
        raise DaemonUnreachableError("bad \x1b[31mnews")

    ask = DaemonAsk(user="kai", run_dir=harness.run_dir, nudge=down, cwd=str(repo))
    with pytest.raises(SessionsNotListedError, match="bad") as seen:
        await ask.live_sessions()
    assert "\x1b" not in str(seen.value)


async def test_an_unreadable_who_reply_is_sessions_that_were_not_listed(
    harness: Harness, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = DaemonClient.request

    async def junk(self: DaemonClient, method: str, **params: JsonValue) -> JsonValue:
        if method != "who":
            return await real(self, method, **params)
        return {"error": False, "data": "not a list", "text": "odd \x1b]0;t\x07"}

    monkeypatch.setattr(DaemonClient, "request", junk)
    ask = _ask(harness, repo)
    with pytest.raises(SessionsNotListedError) as seen:
        await ask.live_sessions()
    assert str(seen.value).isprintable()


async def test_a_daemon_that_cannot_be_reached_is_a_check_that_was_not_sent(
    harness: Harness, repo: Path
) -> None:
    def down() -> int:
        raise DaemonUnreachableError("biffd is not answering")

    ask = DaemonAsk(user="kai", run_dir=harness.run_dir, nudge=down, cwd=str(repo))
    with pytest.raises(CheckNotSentError, match="not answering"):
        await ask.confirmed("kai:abc", 0)


async def test_a_reason_biffd_gives_is_stripped_of_escapes(
    harness: Harness, repo: Path
) -> None:
    def down() -> int:
        raise DaemonUnreachableError("bad \x1b[31mnews")

    ask = DaemonAsk(user="kai", run_dir=harness.run_dir, nudge=down, cwd=str(repo))
    with pytest.raises(CheckNotSentError) as seen:
        await ask.confirmed("kai:abc", 0)
    assert "\x1b" not in str(seen.value)


@pytest.mark.parametrize(
    "reply",
    [
        {"error": True, "text": "no \x1b[31mway\nhome"},
        {"error": False, "data": "not a dict", "text": "odd \x1b]0;t\x07reply"},
    ],
)
async def test_a_refusal_in_a_reply_is_stripped_of_control_characters(
    harness: Harness,
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    reply: dict[str, object],
) -> None:
    async def refuse(_self: DaemonAsk, _key: str, _seconds: float) -> object:
        return reply

    monkeypatch.setattr(DaemonAsk, "_ask", refuse)
    ask = DaemonAsk(user="kai", run_dir=harness.run_dir, nudge=lambda: 0, cwd=str(repo))
    with pytest.raises(CheckNotSentError) as seen:
        await ask.confirmed("kai:abc", 0)
    assert str(seen.value).isprintable()


async def test_an_unreadable_reply_is_a_check_that_was_not_sent(
    harness: Harness, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def junk(_self: DaemonAsk, _key: str, _seconds: float) -> object:
        return "junk"

    monkeypatch.setattr(DaemonAsk, "_ask", junk)
    ask = DaemonAsk(user="kai", run_dir=harness.run_dir, nudge=lambda: 0, cwd=str(repo))
    with pytest.raises(CheckNotSentError, match="biff daemon restart"):
        await ask.confirmed("kai:abc", 0)


async def test_a_float_wait_reaches_the_session(
    harness: Harness, bus: TalkBus, repo: Path
) -> None:
    """The doctor's wait is a float; the daemon method takes whole seconds."""
    kai, key = await _session(harness, bus)
    asked = asyncio.ensure_future(_ask(harness, repo).confirmed(key, 5.0))
    token = _token(await asyncio.wait_for(kai.next_event(), _SOON))
    await kai.request("channel_ack", token=token)
    assert await asked is True


async def test_the_doctor_with_its_default_wait_reaches_a_real_session(
    harness: Harness, bus: TalkBus, repo: Path
) -> None:
    """ChannelCheckReport's default wait and the real DaemonAsk, end to end."""
    kai, _key = await _session(harness, bus, str(repo))
    await kai.request("who")  # the first request registers the session's presence
    report = ChannelCheckReport(("kai",), ask=lambda: _ask(harness, repo))
    lines = asyncio.ensure_future(report.results())
    token = _token(await asyncio.wait_for(kai.next_event(), _SOON))
    await kai.request("channel_ack", token=token)
    (line,) = await lines
    assert line.message.endswith("channel live")


async def test_a_second_doctor_run_inside_a_minute_is_told_it_was_refused(
    harness: Harness, bus: TalkBus, repo: Path
) -> None:
    """The refusal reaches the doctor at once, not after it waited out the check."""
    kai, key = await _session(harness, bus)
    first = asyncio.ensure_future(_ask(harness, repo).confirmed(key, 5))
    await kai.request(
        "channel_ack", token=_token(await asyncio.wait_for(kai.next_event(), _SOON))
    )
    assert await first is True
    with pytest.raises(CheckNotSentError, match=r"refused: rate-limited \(60 s\)"):
        await asyncio.wait_for(_ask(harness, repo).confirmed(key, 20), 5)


async def test_a_refusal_is_logged_by_the_daemon(
    harness: Harness, bus: TalkBus, repo: Path, caplog: pytest.LogCaptureFixture
) -> None:
    kai, key = await _session(harness, bus)
    first = asyncio.ensure_future(_ask(harness, repo).confirmed(key, 5))
    await kai.request(
        "channel_ack", token=_token(await asyncio.wait_for(kai.next_event(), _SOON))
    )
    await first
    with caplog.at_level("WARNING"), pytest.raises(CheckNotSentError):
        await _ask(harness, repo).confirmed(key, 20)
    assert "channel check refused" in caplog.text


async def test_the_doctor_lists_sessions_through_biffd_on_a_local_relay(
    harness: Harness, repo: Path
) -> None:
    """No relay object: the session list comes from biffd, which has a local relay."""
    kai = await harness.connect("s-kai", "kai", client="mcp", cwd=str(repo))
    await kai.request("who")  # the first request registers the session's presence
    report = ChannelCheckReport(("kai",), ask=lambda: _ask(harness, repo), timeout=0)
    (line,) = await report.results()
    assert line.message.startswith("kai:")
    assert "not sent" in line.message
    assert "NATS" in line.message


async def test_the_doctor_skips_the_sessions_of_other_handles(
    harness: Harness, repo: Path
) -> None:
    eric = await harness.connect("s-eric", "eric", client="mcp", cwd=str(repo))
    await eric.request("who")
    report = ChannelCheckReport(("kai",), ask=lambda: _ask(harness, repo), timeout=0)
    (line,) = await report.results()
    assert "nothing to check" in line.message


async def _lines(harness: Harness, repo: Path) -> tuple[str, ...]:
    """Run the doctor's channel report once, as a fresh ``biff doctor`` does."""
    report = ChannelCheckReport(("kai",), ask=lambda: _ask(harness, repo), timeout=0)
    return tuple(line.message for line in await report.results())


async def test_checks_sent_together_all_reach_biffd(
    harness: Harness, repo: Path
) -> None:
    """One session sends several checks at once; none replaces another's connection."""
    for name in ("s-one", "s-two"):
        client = await harness.connect(name, "kai", client="mcp", cwd=str(repo))
        await client.request("who")
    lines = await _lines(harness, repo)
    assert len(lines) == 2
    assert all("not sent" in line and "NATS" in line for line in lines)


async def test_a_malformed_who_row_is_sessions_that_were_not_listed(
    harness: Harness, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = DaemonClient.request

    async def malformed(
        self: DaemonClient, method: str, **params: JsonValue
    ) -> JsonValue:
        if method != "who":
            return await real(self, method, **params)
        return {"error": False, "data": [{"user": ""}], "text": ""}

    monkeypatch.setattr(DaemonClient, "request", malformed)
    with pytest.raises(SessionsNotListedError) as seen:
        await _ask(harness, repo).live_sessions()
    assert (
        str(seen.value)
        == "biffd sent a reply this biff cannot read; run: biff daemon restart"
    )


async def test_a_refused_status_shows_the_reason_biffd_gave(
    harness: Harness, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = DaemonClient.request

    async def refused(
        self: DaemonClient, method: str, **params: JsonValue
    ) -> JsonValue:
        if method != "status":
            return await real(self, method, **params)
        return {"error": True, "text": "status is not for you"}

    monkeypatch.setattr(DaemonClient, "request", refused)
    with pytest.raises(SessionsNotListedError, match="status is not for you"):
        await _ask(harness, repo).live_sessions()
