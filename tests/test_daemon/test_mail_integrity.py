"""Mail the daemon serves is neither delivered twice, lost, nor miscounted.

Two relay behaviours matter: a relay whose fetch leaves mail unread until it is
marked read (the local relay), and one whose fetch consumes it, here capped at
the size of one pull as the NATS relay is.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast

import pytest

from biff.client.connection import DaemonClient
from biff.client.errors import DaemonError, RequestTimeoutError
from biff.client.identity import ClientIdentity
from biff.daemon.connection import ConnectionHandler
from biff.frame_reply import Reply
from biff.frames import Frames
from biff.relay import LocalRelay
from tests.test_daemon.consuming import ConsumingRelay

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from websockets.asyncio.server import ServerConnection

    from biff.frame_proof import Proof
    from biff.frames import AnyFrame, Event
    from biff.models import Message, UnreadSummary
    from tests.test_daemon.conftest import Harness

_PULL_CAP = 100
_WAIT = 3.0


class CappedRelay(ConsumingRelay):
    """A consuming relay whose one fetch returns at most ``_PULL_CAP`` messages."""

    async def fetch_user_inbox(self, user: str) -> list[Message]:
        unread = (await LocalRelay.fetch_user_inbox(self, user))[:_PULL_CAP]
        await LocalRelay.mark_read_user_inbox(self, user, [m.id for m in unread])
        return unread


class SlowLocalRelay(LocalRelay):
    """A local relay whose broadcast fetch can be made slower than a client waits."""

    delay = 0.0

    async def fetch_user_inbox(self, user: str) -> list[Message]:
        unread = await super().fetch_user_inbox(user)
        await asyncio.sleep(type(self).delay)
        return unread


class SlowConsumingRelay(ConsumingRelay):
    """A consuming relay whose broadcast fetch can outlast a client's patience."""

    delay = 0.0

    async def fetch_user_inbox(self, user: str) -> list[Message]:
        unread = await super().fetch_user_inbox(user)
        await asyncio.sleep(type(self).delay)
        return unread


def _bodies(result: object) -> list[str]:
    rows = cast("list[dict[str, str]]", cast("dict[str, object]", result)["data"])
    return [row["body"] for row in rows]


def _more(result: object) -> int:
    return cast("int", cast("dict[str, object]", result).get("more", 0))


async def test_two_sessions_sharing_a_broadcast_inbox_never_get_one_message_twice(
    harness: Harness,
) -> None:
    first = await harness.connect("s-one", "kai")
    second = await harness.connect("s-two", "kai")
    eric = await harness.connect("s-eric", "eric")
    sent = [f"m{n:03d} " + "x" * 200 for n in range(20)]
    for body in sent:
        await eric.request("write", to="kai", message=body)
    received: list[str] = []
    for _ in range(20):
        for session in (first, second):
            received += _bodies(await session.request("read"))
    assert sorted(received) == sorted(sent)


async def test_a_consuming_relay_reports_mail_beyond_one_pull_as_more(
    harness: Harness,
) -> None:
    harness.factory.relay_type = CappedRelay
    harness.daemon._core.methods._read._budget = 200_000
    kai = await harness.connect("s-kai", "kai")
    eric = await harness.connect("s-eric", "eric")
    total = _PULL_CAP + 30
    for n in range(total):
        await eric.request("write", to="kai", message=f"m{n:03d}")
    first = await kai.request("read")
    assert (len(_bodies(first)), _more(first)) == (_PULL_CAP, 30)
    received = _bodies(first)
    for _ in range(5):
        if not _more(first):
            break
        first = await kai.request("read")
        received += _bodies(first)
    assert (len(received), len(set(received)), _more(first)) == (total, total, 0)


async def test_mail_held_in_the_outbox_is_in_a_reconnecting_clients_unread_count(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness.factory.relay_type = ConsumingRelay
    kai = await harness.connect("s-kai", "kai")
    eric = await harness.connect("s-eric", "eric")
    for n in range(3):
        await eric.request("write", to="kai", message=f"held {n}")

    async def failing_send(_ws: object, _frame: object) -> bool:
        return False  # the connection went away before the reply left

    with monkeypatch.context() as patch:
        patch.setattr(ConnectionHandler, "_send", staticmethod(failing_send))
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(kai.request("read"), 0.3)
    reconnected = await harness.connect("s-kai", "kai")
    await reconnected.subscribe()
    event = await asyncio.wait_for(reconnected.next_event(), _WAIT)
    assert (event.kind, event.data) == ("unread", {"count": 3})


async def _short_patience_client(harness: Harness, timeout: float) -> DaemonClient:
    client = await DaemonClient.connect(
        run_dir=harness.run_dir,
        port=harness.daemon.port,
        identity=ClientIdentity(
            client="cli", session_id="s-kai", cwd="/work/repo", user="kai"
        ),
        request_timeout=timeout,
    )
    harness.clients.append(client)
    return client


@pytest.mark.parametrize("relay_type", [SlowLocalRelay, SlowConsumingRelay])
async def test_a_reply_the_client_gave_up_on_does_not_consume_the_mail(
    harness: Harness,
    monkeypatch: pytest.MonkeyPatch,
    relay_type: Callable[[Path], LocalRelay],
) -> None:
    harness.factory.relay_type = relay_type
    carried: list[Reply] = []
    written = asyncio.Event()
    send = ConnectionHandler._send  # pyright: ignore[reportPrivateUsage]

    async def recording_send(
        ws: ServerConnection, frame: Reply | Event | Proof
    ) -> bool:
        sent = await send(ws, frame)
        if sent and isinstance(frame, Reply) and frame.needs_ack:
            carried.append(frame)  # a success reply that carries mail
            written.set()
        return sent

    decode = Frames.decode
    reader_took = asyncio.Event()

    def recording_decode(text: str) -> AnyFrame:
        frame = decode(text)
        if isinstance(frame, Reply) and carried and frame.id == carried[0].id:
            reader_took.set()  # the client reader has this frame in hand
        return frame

    kai = await _short_patience_client(harness, 0.1)
    eric = await harness.connect("s-eric", "eric")
    await eric.request("write", to="kai", message="do not lose me")
    monkeypatch.setattr(relay_type, "delay", 0.25)
    monkeypatch.setattr(ConnectionHandler, "_send", staticmethod(recording_send))
    monkeypatch.setattr(Frames, "decode", staticmethod(recording_decode))
    with pytest.raises(RequestTimeoutError):
        await kai.request("read")  # the daemon replies after the client left
    await asyncio.wait_for(written.wait(), _WAIT)  # the late reply was written
    assert _bodies(carried[0].result) == ["do not lose me"]
    await asyncio.wait_for(reader_took.wait(), _WAIT)
    monkeypatch.setattr(relay_type, "delay", 0.0)
    # The daemon finishes an ack before it dispatches the next frame of the
    # connection, so an ack the reader sent for the abandoned reply is handled
    # before this read runs.
    assert _bodies(await kai.request("read")) == ["do not lose me"]


@pytest.mark.parametrize("harness", [0.5], indirect=True)
async def test_a_read_the_daemon_timed_out_does_not_lose_the_mail_it_fetched(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness.factory.relay_type = SlowConsumingRelay
    kai = await _short_patience_client(harness, _WAIT)
    eric = await harness.connect("s-eric", "eric")
    await eric.request("write", to="kai", message="do not lose me")
    # Longer than the daemon's own request timeout (0.5 s, set above): the
    # daemon cancels the read after the relay consumed the mail.
    monkeypatch.setattr(SlowConsumingRelay, "delay", 0.7)
    with pytest.raises(DaemonError, match="timed out"):
        await kai.request("read")
    monkeypatch.setattr(SlowConsumingRelay, "delay", 0.0)
    assert _bodies(await kai.request("read")) == ["do not lose me"]


class SummaryFailsRelay(ConsumingRelay):
    """A consuming relay whose backlog summary fails after a good fetch."""

    async def get_unread_summary(self, session_key: str) -> UnreadSummary:
        msg = "backlog summary unavailable"
        raise OSError(msg)


async def test_a_backlog_summary_failure_still_delivers_the_fetched_batch(
    harness: Harness,
) -> None:
    harness.factory.relay_type = SummaryFailsRelay
    kai = await harness.connect("s-kai", "kai")
    eric = await harness.connect("s-eric", "eric")
    await eric.request("write", to="kai", message="deliver me")
    assert _bodies(await kai.request("read")) == ["deliver me"]
