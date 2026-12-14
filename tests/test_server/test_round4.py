"""Round-4: the degraded marker is state, a death is judged by liveness passes."""

from __future__ import annotations

import logging
import uuid
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

import anyio
from mcp.server.session import ServerSession
from mcp.shared.message import SessionMessage

from biff.channel_unavailable import ChannelUnavailableError
from biff.models import Message
from biff.nats_relay import NatsRelay
from biff.relay import LocalRelay
from biff.server import channel
from biff.server.channel import ChannelLink
from biff.server.process_session import PROCESS_SESSION

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    import pytest

_MARK = "[biff: notifications"


class TestReadingSharedMailPokesTheSiblings:
    async def test_marking_a_broadcast_read_pokes_the_users_other_sessions(
        self,
    ) -> None:
        relay = NatsRelay(url="tls://fake:4222", repo_name="test")
        poke = AsyncMock()
        relay._publish_inbox_notification = poke  # type: ignore[method-assign]
        await relay.mark_read_user_inbox("kai", [uuid.uuid4()])
        poke.assert_awaited_once_with("test", "kai")


class _CountingIds(list["uuid.UUID"]):
    """A sequence of ids that counts how often it is iterated."""

    iterations = 0

    def __iter__(self) -> Iterator[uuid.UUID]:
        type(self).iterations += 1
        return super().__iter__()


class TestMarkingReadBuildsTheIdSetOnce:
    async def test_the_ids_are_iterated_once_for_the_whole_mailbox(
        self, tmp_path: Path
    ) -> None:
        relay = LocalRelay(tmp_path)
        messages = [
            Message(from_user="eric", to_user="kai", body=str(i)) for i in range(40)
        ]
        for message in messages:
            await relay.deliver(message)
        ids = _CountingIds(m.id for m in messages[:5])
        await relay.mark_read_user_inbox("kai", ids)
        assert _CountingIds.iterations == 1


def _owing_link(
    monkeypatch: pytest.MonkeyPatch, *, window: float = 0.0, backoff: float = 0.0
) -> ChannelLink:
    monkeypatch.setattr(channel, "HANDSHAKE_WINDOW", window)
    monkeypatch.setattr(channel, "CHANNEL_BACKOFF", backoff)
    link = ChannelLink()
    link.observe(anyio.create_memory_object_stream[SessionMessage](1)[0])
    PROCESS_SESSION.handshake_delivery.serve_single_connection(link)
    return link


class TestOnlyAPlausibleRetryIsArmed:
    def test_no_session_after_the_window_arms_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        link = _owing_link(monkeypatch, window=0.0, backoff=5.0)
        link.failed("send", ChannelUnavailableError("no session"))  # a back-off runs
        delivery = PROCESS_SESSION.handshake_delivery
        delivery._pending_notify = True
        assert delivery.seconds_until_retry() is None

    def test_a_closed_link_arms_nothing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        link = _owing_link(monkeypatch, backoff=5.0)
        delivery = PROCESS_SESSION.handshake_delivery
        delivery._pending_notify = True
        delivery._session = MagicMock(spec=ServerSession)
        link.failed("send", TimeoutError())
        assert delivery.seconds_until_retry() is not None  # open: retried
        link.detach()
        assert delivery.seconds_until_retry() is None  # the connection is gone

    async def test_three_timeouts_in_a_row_stop_the_arming(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        _owing_link(monkeypatch, backoff=0.0)
        delivery = PROCESS_SESSION.handshake_delivery
        session = MagicMock(spec=ServerSession, protocol_version="2025-11-25")
        session.send_tool_list_changed = AsyncMock(side_effect=TimeoutError)
        await delivery.capture_session(session)
        delivery._pending_notify = True
        monkeypatch.setattr(channel, "CHANNEL_BACKOFF", 5.0)
        armed: list[bool] = []
        for _ in range(4):
            monkeypatch.setattr(channel, "CHANNEL_BACKOFF", 0.0)
            with caplog.at_level(logging.INFO):
                await delivery.flush_owed()
            armed.append(delivery.seconds_until_retry() is not None)
        assert armed == [True, True, False, False]
        assert any("gave up" in r.getMessage() for r in caplog.records)

    def test_a_debt_sendable_now_is_zero_not_none(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _owing_link(monkeypatch, backoff=5.0)
        delivery = PROCESS_SESSION.handshake_delivery
        delivery._pending_notify = True
        delivery._session = MagicMock(spec=ServerSession)
        assert delivery.seconds_until_retry() == 0.0


class TestTheStatusFileIsNotRewrittenWhenUnchanged:
    def test_an_identical_write_leaves_the_file_alone(self, tmp_path: Path) -> None:
        from biff.models import UnreadSummary
        from biff.plugins.claude_code.unread_file import write_unread_file
        from biff.unread_status import UnreadStatus

        path = tmp_path / "unread.json"
        status = UnreadStatus(
            UnreadSummary(count=0),
            repo_name="r",
            user="kai",
            tty_name="t",
            biff_enabled=True,
        )
        write_unread_file(path, status)
        first = path.stat().st_mtime_ns
        write_unread_file(path, status)
        assert path.stat().st_mtime_ns == first


class TestAFailedInboxPokeIsLoggedPerEpisode:
    async def test_onset_then_quiet_then_recovery(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        relay = NatsRelay(url="tls://fake:4222", repo_name="test")
        down = [True]

        async def live_client() -> MagicMock:
            if down[0]:
                msg = "nats unreachable"
                raise ConnectionError(msg)
            return MagicMock(publish=AsyncMock())

        relay._live_nc_or_reconnect = live_client  # type: ignore[method-assign]
        with caplog.at_level(logging.INFO, logger="biff.nats_relay"):
            for _ in range(3):
                await relay.mark_read_user_inbox("kai", [uuid.uuid4()])
            down[0] = False
            await relay.mark_read_user_inbox("kai", [uuid.uuid4()])
        loud = [r for r in caplog.records if r.levelno >= logging.WARNING]
        assert [
            ("failed" in r.getMessage(), "recovered" in r.getMessage()) for r in loud
        ] == [
            (True, False),
            (False, True),
        ]
