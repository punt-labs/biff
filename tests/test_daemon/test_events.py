"""Exercise the events socket through an isolated Starlette route."""

from __future__ import annotations

import asyncio
from itertools import count
from threading import Event
from typing import TYPE_CHECKING, cast

import pytest
from starlette.applications import Starlette
from starlette.routing import WebSocketRoute
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from biff.daemon.events.delivery import Delivery
from biff.daemon.events.router import EventRouter, _Ack
from biff.daemon.operations.arrivals_reading import ArrivalsReading
from biff.daemon.operations.core import DaemonCore
from biff.daemon.operations.methods import Methods
from biff.daemon.operations.session_registrar import SessionRegistrar
from biff.daemon.operations.session_standing import SessionStanding
from biff.daemon.stores.relay_wiring import RelayWiring
from biff.wire.frame_client import Hello
from biff.wire.frame_proof import Challenge, Handshake, Proof
from biff.wire.frame_reply import Reply
from biff.wire.frames import Frames
from tests.test_daemon.conftest import CountingFactory, FakeResolver
from tests.test_daemon.test_rest_interface import _client

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from pydantic import JsonValue
    from starlette.testclient import WebSocketTestSession
    from starlette.websockets import WebSocket

    from biff.wire.relay_seed import RelaySeed
    from tests.test_daemon.conftest import Harness

_TOKEN = Handshake.fresh_nonce()
_HEADERS = {"Authorization": f"Bearer {_TOKEN}"}


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def events(
    harness: Harness, tmp_path: Path, relay_seed: RelaySeed, clock: Clock
) -> Iterator[tuple[TestClient, DaemonCore]]:
    wiring = RelayWiring(
        FakeResolver(harness.relays_dir), CountingFactory(), relay_seed
    )
    sessions = SessionRegistrar.table(
        SessionRegistrar.Pace(60, 60), wiring.records(tmp_path / "records")
    )
    core = DaemonCore(
        resolver=wiring.resolver(),
        pool=wiring.pool(),
        sessions=sessions,
        methods=Methods(harness.sessions, sessions, annotate_status=lambda x: x),
        seq=count(1),
        poll_interval=0.02,
        attach_timeout=5,
        request_timeout=5,
        relay_seed=relay_seed,
    )

    async def endpoint(socket: WebSocket) -> None:
        await router.serve(socket, core, _TOKEN)

    router = EventRouter(clock=clock, capacity=2)

    async def borrowed(socket: WebSocket) -> None:
        await router.serve(socket, core, _TOKEN, bound=socket.app.state.bound)

    app = Starlette(
        routes=[
            WebSocketRoute("/events", endpoint),
            WebSocketRoute("/borrowed", borrowed),
        ]
    )
    with TestClient(app) as client:
        yield client, core
        assert client.portal is not None
        client.portal.call(core.pool.close)


def _hello(ws: WebSocketTestSession, run: str = "run1", token: str = _TOKEN) -> None:
    challenge = Challenge.fresh()
    ws.send_text(Frames.encode(challenge))
    proof = Frames.decode(ws.receive_text())
    assert isinstance(proof, Proof) and proof.valid_for(challenge, _TOKEN)
    hello = Hello(
        mac=Handshake.client_mac(token, proof.daemon_nonce, challenge.client_nonce),
        client="cli",
        session_id="s-kai",
        main_agent_id=run,
        cwd="/work/repo",
        user="kai",
    )
    ws.send_text(Frames.encode(hello))
    reply = Frames.decode(ws.receive_text())
    assert isinstance(reply, Reply) and reply.id == 0 and reply.error is None


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer wrong"},
        {"Authorization": _TOKEN},
        {**_HEADERS, "Origin": "https://example.org"},
    ],
)
def test_bearer_required_before_accept(
    events: tuple[TestClient, DaemonCore], headers: dict[str, str]
) -> None:
    client, core = events
    with (
        pytest.raises(WebSocketDisconnect) as closed,
        client.websocket_connect("/events", headers=headers),
    ):
        pytest.fail("accepted invalid credentials")
    assert closed.value.code == 1008
    assert not core.sessions.statuses


def test_bearer_alone_cannot_attach(events: tuple[TestClient, DaemonCore]) -> None:
    client, core = events
    with client.websocket_connect("/events", headers=_HEADERS) as ws:
        with pytest.raises(WebSocketDisconnect) as closed:
            _hello(ws, token=Handshake.fresh_nonce())
        assert closed.value.code == 1008
    assert not core.sessions.statuses


def test_validated_ack_is_immutable() -> None:
    ack = _Ack(type="ack", seq=1)
    with pytest.raises(ValueError, match="frozen"):
        ack.seq = 2


async def test_mail_ack_does_not_block_wall_observation(
    events: tuple[TestClient, DaemonCore],
    harness: Harness,
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _ = events
    eric = await harness.connect("s-eric", "eric")
    seen = Event()
    original = Delivery.new_wall

    def observed(self: Delivery, posted: str) -> bool:
        changed = original(self, posted)
        if changed:
            seen.set()
        return changed

    acknowledge = Delivery.acknowledge

    def acknowledged(self: Delivery, number: int) -> bool:
        # Advance only after the daemon accepts the ack. Advancing on the
        # client first can legitimately trigger a retry of the previous notice.
        accepted = acknowledge(self, number)
        if accepted:
            clock.now += 31
        return accepted

    monkeypatch.setattr(Delivery, "acknowledge", acknowledged)
    monkeypatch.setattr(Delivery, "new_wall", observed)
    with client.websocket_connect("/events", headers=_HEADERS) as ws:
        _hello(ws)
        assert ws.receive_json()["type"] == "snapshot"
        await eric.request("write", to="kai", message="private")
        assert ws.receive_json()["kind"] == "mail"
        for message in ("one", "two"):
            seen.clear()
            await eric.request("wall", message=message, duration="1h")
            assert await asyncio.to_thread(seen.wait, 2)
        for number in (1, 2):
            ws.send_json({"type": "ack", "seq": number})
            assert ws.receive_json() == {
                "type": "notice",
                "seq": number + 1,
                "kind": "wall",
            }


async def test_snapshot_and_content_free_retry_until_matching_ack(
    events: tuple[TestClient, DaemonCore], harness: Harness, clock: Clock
) -> None:
    client, core = events
    eric = await harness.connect("s-eric", "eric")
    await eric.request("write", to="kai", message="secret body")
    await eric.request("wall", message="secret wall", duration="1h")
    with client.websocket_connect("/events", headers=_HEADERS) as ws:
        _hello(ws)
        assert ws.receive_json() == {"type": "snapshot", "count": 1}
        wall = ws.receive_json()
        seq = wall["seq"]
        assert wall == {"type": "notice", "seq": seq, "kind": "wall"}
        ws.send_json({"type": "ack", "seq": seq + 1})
        clock.now += 30
        assert ws.receive_json() == wall
        ws.send_json({"type": "ack", "seq": seq})
        await eric.request("write", to="kai", message="second secret")
        mail = ws.receive_json()
        assert mail == {"type": "notice", "seq": mail["seq"], "kind": "mail"}
        assert mail["seq"] > seq
    assert core.sessions.statuses[0].attached == 0


async def test_reconnect_retries_old_number_before_next_mail(
    events: tuple[TestClient, DaemonCore], harness: Harness, clock: Clock
) -> None:
    client, _ = events
    eric = await harness.connect("s-eric", "eric")
    kai = await harness.connect("s-kai", "kai", main_agent_id="run1")
    first = {"type": "notice", "kind": "mail", "seq": 1}
    with client.websocket_connect("/events", headers=_HEADERS) as ws:
        _hello(ws)
        assert ws.receive_json() == {"type": "snapshot", "count": 0}
        await eric.request("write", to="kai", message="first")
        assert ws.receive_json() == first
    await eric.request("write", to="kai", message="second")
    with client.websocket_connect("/events", headers=_HEADERS) as ws:
        _hello(ws)
        poll = cast("dict[str, dict[str, int]]", await kai.request("arrivals"))
        assert poll["data"]["unread"] == 2
        assert ws.receive_json() == {
            "type": "snapshot",
            "count": poll["data"]["unread"],
        }
        ws.send_json({"type": "ack", "seq": 0})
        ws.send_json({"type": "ack", "seq": 2})
        clock.now += 30
        assert ws.receive_json() == first
        ws.send_json({"type": "ack", "seq": 1})
        clock.now += 30
        assert ws.receive_json() == {**first, "seq": 2}
        ws.send_json({"type": "ack", "seq": 1})
        clock.now += 30
        assert ws.receive_json() == {**first, "seq": 2}
        ws.send_json({"type": "ack", "seq": 2})


async def test_other_client_cannot_ack_and_reconnect_cannot_reset_rate(
    events: tuple[TestClient, DaemonCore], harness: Harness, clock: Clock
) -> None:
    client, _ = events
    eric = await harness.connect("s-eric", "eric")
    await eric.request("wall", message="private", duration="1h")
    other = {**_HEADERS, "X-Biff-Client-Id": "second"}
    with client.websocket_connect("/events", headers=_HEADERS) as ws:
        _hello(ws)
        assert ws.receive_json()["type"] == "snapshot"
        first = ws.receive_json()
    with client.websocket_connect("/events", headers=other) as ws:
        _hello(ws)
        assert ws.receive_json()["type"] == "snapshot"
        assert ws.receive_json() == first
        ws.send_json({"type": "ack", "seq": 1})
        _finish(ws)
    clock.now = 29
    with client.websocket_connect("/events", headers=_HEADERS) as ws:
        _hello(ws)
        assert ws.receive_json()["type"] == "snapshot"
        _finish(ws)
    clock.now = 30
    with client.websocket_connect("/events", headers=_HEADERS) as ws:
        _hello(ws)
        assert ws.receive_json()["type"] == "snapshot"
        assert ws.receive_json() == first


def _finish(ws: WebSocketTestSession) -> None:
    """A protocol close must be next; any queued notice fails the test."""
    ws.send_text("invalid")
    with pytest.raises(WebSocketDisconnect) as closed:
        ws.receive_text()
    assert closed.value.code == 1002


async def test_mesg_off_holds_first_send_and_retries(
    events: tuple[TestClient, DaemonCore],
    harness: Harness,
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _ = events
    checked = Event()
    facts = SessionStanding.facts

    async def observe(standing: SessionStanding) -> dict[str, JsonValue]:
        result = await facts(standing)
        if result["mesg"] is False:
            checked.set()
        return result

    monkeypatch.setattr(SessionStanding, "facts", observe)
    kai = await harness.connect("s-kai", "kai", main_agent_id="run1")
    eric = await harness.connect("s-eric", "eric")
    await eric.request("wall", message="private", duration="1h")
    for now in (0, 30):
        await kai.request("mesg", value="off")
        clock.now = now
        checked.clear()
        with client.websocket_connect("/events", headers=_HEADERS) as ws:
            _hello(ws)
            assert ws.receive_json()["type"] == "snapshot"
            assert checked.wait(2)
            _finish(ws)
        await kai.request("mesg", value="on")
        with client.websocket_connect("/events", headers=_HEADERS) as ws:
            _hello(ws)
            assert ws.receive_json()["type"] == "snapshot"
            assert ws.receive_json() == {"type": "notice", "seq": 1, "kind": "wall"}


def test_rate_charges_every_retry_and_future_ack_cannot_retire_unsent() -> None:
    delivery = Delivery()
    delivery.change("mail")
    delivery.acknowledge(1)
    assert delivery.pending == "mail"
    for attempt in range(10):
        at = 30.0 * attempt
        assert delivery.allowed("mail", at)
        assert delivery.record("mail", at) == 1
        assert not delivery.allowed("mail", at + 29)
    assert not delivery.allowed("wall", 599)
    assert delivery.allowed("wall", 600)
    delivery.acknowledge(1)
    assert delivery.pending is None


async def test_two_live_inbox_changes_have_consecutive_numbers(
    events: tuple[TestClient, DaemonCore], harness: Harness, clock: Clock
) -> None:
    client, _ = events
    eric = await harness.connect("s-eric", "eric")
    with client.websocket_connect("/events", headers=_HEADERS) as ws:
        _hello(ws)
        assert ws.receive_json()["type"] == "snapshot"
        for number in (1, 2):
            await eric.request("write", to="kai", message=f"private {number}")
            clock.now = (number - 1) * 30
            assert ws.receive_json() == {
                "type": "notice",
                "kind": "mail",
                "seq": number,
            }
            ws.send_json({"type": "ack", "seq": number})
        _finish(ws)


def test_retention_is_bounded_and_expires_idle_entries(
    events: tuple[TestClient, DaemonCore], clock: Clock
) -> None:
    client, _ = events
    for name in ("a", "b", "c", "d"):
        headers = {**_HEADERS, "X-Biff-Client-Id": name}
        with client.websocket_connect("/events", headers=headers) as ws:
            if name == "c":
                with pytest.raises(WebSocketDisconnect) as closed:
                    _hello(ws)
                    ws.receive_text()
                assert closed.value.code == 1013
                clock.now += 3601
            else:
                _hello(ws)
                assert ws.receive_json()["type"] == "snapshot"


def test_invalid_ack_releases_session(events: tuple[TestClient, DaemonCore]) -> None:
    client, core = events
    with client.websocket_connect("/events", headers=_HEADERS) as ws:
        _hello(ws)
        assert ws.receive_json() == {"type": "snapshot", "count": 0}
        ws.send_json({"type": "ack", "seq": True})
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_text()
        assert closed.value.code == 1002
    assert core.sessions.statuses[0].attached == 0


async def test_transient_mark_failure_during_reconnect_keeps_pending_notice(
    events: tuple[TestClient, DaemonCore],
    harness: Harness,
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _ = events
    eric = await harness.connect("s-eric", "eric")
    with client.websocket_connect("/events", headers=_HEADERS) as ws:
        _hello(ws)
        assert ws.receive_json()["type"] == "snapshot"
        await eric.request("write", to="kai", message="pending")
        first = ws.receive_json()
    mark = ArrivalsReading.mark
    calls = count(1)

    async def intermittent(reading: ArrivalsReading) -> int:
        if next(calls) == 2:
            msg = "temporary outage after baseline"
            raise ConnectionError(msg)
        return await mark(reading)

    monkeypatch.setattr(ArrivalsReading, "mark", intermittent)
    clock.now = 30
    with client.websocket_connect("/events", headers=_HEADERS) as ws:
        _hello(ws)
        assert ws.receive_json() == {"type": "snapshot", "count": 1}
        assert ws.receive_json() == first


def test_replace_closes_idle_socket(events: tuple[TestClient, DaemonCore]) -> None:
    client, core = events
    with client.websocket_connect("/events", headers=_HEADERS) as old:
        _hello(old)
        assert old.receive_json() == {"type": "snapshot", "count": 0}
        with client.websocket_connect("/events", headers=_HEADERS) as new:
            _hello(new, "run2")
            assert new.receive_json() == {"type": "snapshot", "count": 0}
            with pytest.raises(WebSocketDisconnect) as closed:
                old.receive_text()
            assert closed.value.code == 1008
    assert core.sessions.statuses[0].attached == 0


async def test_two_offline_arrivals_survive_retries_and_a_later_read(
    events: tuple[TestClient, DaemonCore], harness: Harness, clock: Clock
) -> None:
    client, _ = events
    eric = await harness.connect("s-eric", "eric")
    kai = await harness.connect("s-kai", "kai", main_agent_id="run1")
    first = {"type": "notice", "seq": 1, "kind": "mail"}
    with client.websocket_connect("/events", headers=_HEADERS) as ws:
        _hello(ws)
        assert ws.receive_json() == {"type": "snapshot", "count": 0}
        await eric.request("write", to="kai", message="unconfirmed")
        assert ws.receive_json() == first
    await eric.request("write", to="kai", message="offline one")
    await eric.request("write", to="kai", message="offline two")
    clock.now = 30
    with client.websocket_connect("/events", headers=_HEADERS) as ws:
        _hello(ws)
        assert ws.receive_json() == {"type": "snapshot", "count": 3}
        assert ws.receive_json() == first
        ws.send_json({"type": "ack", "seq": 1})
        clock.now = 60
        assert ws.receive_json() == {**first, "seq": 2}
    await kai.request("read")
    other = {**_HEADERS, "X-Biff-Client-Id": "independent"}
    with client.websocket_connect("/events", headers=other) as ws:
        _hello(ws)
        assert ws.receive_json() == {"type": "snapshot", "count": 0}
        ws.send_json({"type": "ack", "seq": 2})
        _finish(ws)
    clock.now = 90
    with client.websocket_connect("/events", headers=_HEADERS) as ws:
        _hello(ws)
        assert ws.receive_json() == {"type": "snapshot", "count": 0}
        assert ws.receive_json() == {**first, "seq": 2}
        ws.send_json({"type": "ack", "seq": 2})
        clock.now = 120
        assert ws.receive_json() == {**first, "seq": 3}
        ws.send_json({"type": "ack", "seq": 3})
        assert ws.receive_json() == {"type": "notice", "seq": 4, "kind": "unread"}
        ws.send_json({"type": "ack", "seq": 4})
        _finish(ws)


async def test_listener_rejects_raw_token_on_events(harness: Harness) -> None:
    url = f"ws://127.0.0.1:{harness.daemon.port}/events"
    headers = {"Authorization": f"Bearer {harness.run_dir.read_token()}"}
    with pytest.raises(InvalidStatus):
        async with connect(url, additional_headers=headers, proxy=None):
            pytest.fail("accepted a daemon token instead of a session binding")


async def test_borrowed_watch_releases_only_its_subscription(harness: Harness) -> None:
    url = f"ws://127.0.0.1:{harness.daemon.port}/events"
    async with _client(harness, "kai") as kai:
        binding = kai.headers["authorization"].removeprefix("Bearer ")
        headers = {"Authorization": f"Session {binding}", "X-Biff-Client-Id": "one"}
        duplicate = {**headers, "X-Biff-Client-Id": "two"}
        async with connect(url, additional_headers=headers, proxy=None) as ws:
            assert (
                await asyncio.wait_for(ws.recv(), 2) == '{"type":"snapshot","count":0}'
            )
            with pytest.raises((ConnectionClosed, InvalidStatus)):
                async with connect(
                    url, additional_headers=duplicate, proxy=None
                ) as second:
                    await asyncio.wait_for(second.recv(), 2)
            # Wait for the server to finish this watcher before reopening it.
            await ws.send("invalid")
            await asyncio.wait_for(ws.wait_closed(), 2)
            assert ws.close_code == 1002
        assert harness.daemon.status().sessions[0].attached == 1
        async with connect(url, additional_headers=headers, proxy=None) as fresh:
            assert (
                await asyncio.wait_for(fresh.recv(), 2)
                == '{"type":"snapshot","count":0}'
            )
    async with asyncio.timeout(2):
        while harness.daemon.status().sessions[0].attached:
            await asyncio.sleep(0.01)


def test_sparse_marks_prove_arrival_but_do_not_count_messages() -> None:
    delivery = Delivery()
    delivery.reconcile(50, 4)
    baseline = delivery.pending
    assert baseline is None
    delivery.reconcile(1_700_000_000_000, 4)
    sparse = delivery.pending
    assert sparse == "mail"
    assert delivery.record("mail", 0) == 1
    delivery.reconcile(1_700_000_000_000, 4)
    assert delivery.acknowledge(1)
    after_sparse = delivery.pending
    assert after_sparse is None
    delivery.reconcile(1_700_000_000_000, 6)
    assert delivery.record("mail", 30) == 2
    assert delivery.acknowledge(2)
    assert delivery.pending == "mail"
    assert delivery.record("mail", 60) == 3
    assert delivery.acknowledge(3)
    assert delivery.pending is None


async def test_expired_cursor_starts_from_the_current_snapshot(
    events: tuple[TestClient, DaemonCore], harness: Harness, clock: Clock
) -> None:
    client, _ = events
    eric = await harness.connect("s-eric", "eric")
    with client.websocket_connect("/events", headers=_HEADERS) as ws:
        _hello(ws)
        assert ws.receive_json()["count"] == 0
        await eric.request("write", to="kai", message="unconfirmed")
        assert ws.receive_json()["kind"] == "mail"
    clock.now = 3601
    await eric.request("write", to="kai", message="offline")
    with client.websocket_connect("/events", headers=_HEADERS) as ws:
        _hello(ws)
        assert ws.receive_json() == {"type": "snapshot", "count": 2}
        await eric.request("wall", message="new wall", duration="1h")
        assert ws.receive_json() == {"type": "notice", "seq": 1, "kind": "wall"}


async def test_session_disconnect_cancels_borrowed_watch(harness: Harness) -> None:
    url = f"ws://127.0.0.1:{harness.daemon.port}/events"
    async with _client(harness, "kai") as kai:
        binding = kai.headers["authorization"].removeprefix("Bearer ")
        headers = {"Authorization": f"Session {binding}", "X-Biff-Client-Id": "one"}
        ws = await connect(url, additional_headers=headers, proxy=None)
        assert await asyncio.wait_for(ws.recv(), 2) == '{"type":"snapshot","count":0}'
    async with ws:
        await asyncio.wait_for(ws.wait_closed(), 2)
        assert ws.close_code == 1008
    assert harness.daemon.status().sessions[0].attached == 0


def test_duplicate_borrowed_watch_does_not_consume_a_client_slot(
    events: tuple[TestClient, DaemonCore],
) -> None:
    client, core = events
    assert client.portal is not None
    hello = Hello(
        client="cli", session_id="s-kai", user="kai", cwd="/work/repo", mac="0" * 64
    )
    resolved = client.portal.call(core.resolver.resolve, hello)
    bound = client.portal.call(core.sessions.open, hello, resolved, core.pool)
    assert isinstance(client.app, Starlette)
    client.app.state.bound = bound
    try:
        with client.websocket_connect(
            "/borrowed", headers={"X-Biff-Client-Id": "first"}
        ) as first:
            assert first.receive_json()["type"] == "snapshot"
            with (
                pytest.raises(WebSocketDisconnect),
                client.websocket_connect(
                    "/borrowed", headers={"X-Biff-Client-Id": "duplicate"}
                ) as duplicate,
            ):
                duplicate.receive_text()
            _finish(first)
        with client.websocket_connect(
            "/borrowed", headers={"X-Biff-Client-Id": "fresh"}
        ) as fresh:
            assert fresh.receive_json()["type"] == "snapshot"
    finally:
        client.portal.call(core.sessions.release, bound)
    assert core.sessions.statuses[0].attached == 0
