"""A connection is proven both ways; the token itself never crosses the wire."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
from contextlib import suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

import pytest
from websockets.asyncio.client import ClientConnection, connect
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed
from websockets.typing import Origin

from biff.client.connection import DaemonClient
from biff.client.errors import ConnectionLostError, DaemonError, UnprovenDaemonError
from biff.client.identity import ClientIdentity
from biff.daemon.domain.refusal import HandshakeRefusedError
from biff.daemon.operations.handshake import ServerHandshake
from biff.daemon.operations.request_answerer import RequestAnswerer
from biff.wire.frame_ack import Ack
from biff.wire.frame_base import PROTOCOL_VERSION
from biff.wire.frame_client import Hello, Request, Subscribe
from biff.wire.frame_proof import Challenge, Handshake, Proof
from biff.wire.frame_reply import ErrorCode, Reply
from biff.wire.frames import Frames
from biff.wire.run_dir import RunDir

if TYPE_CHECKING:
    from pathlib import Path

    from biff.daemon.operations.core import DaemonCore
    from biff.daemon.operations.wire import Wire
    from tests.test_daemon.conftest import Harness

_MARKER = "impostor-must-never-see-this-token-AAAAAAAA"  # a valid shape


@dataclass
class Opened:
    """A connection that has completed the daemon's half of the handshake."""

    ws: ClientConnection
    challenge: Challenge
    proof: Proof

    def hello(self, token: str, **overrides: object) -> Hello:
        """A hello whose MAC is bound to this connection's two nonces."""
        mac = Handshake.client_mac(
            token, self.proof.daemon_nonce, self.challenge.client_nonce
        )
        fields: dict[str, object] = {
            "mac": mac,
            "client": "cli",
            "session_id": "s-kai",
            "main_agent_id": "m1",
            "cwd": "/work/repo",
            "user": "kai",
            **overrides,
        }
        return Hello.model_validate(fields)


async def _open(harness: Harness, path: str = "/") -> Opened:
    ws = await connect(f"ws://127.0.0.1:{harness.daemon.port}{path}")
    challenge = Challenge.fresh()
    await ws.send(Frames.encode(challenge))
    proof = Frames.decode(str(await ws.recv()))
    assert isinstance(proof, Proof)
    assert proof.valid_for(challenge, harness.run_dir.read_token())
    return Opened(ws, challenge, proof)


async def _closes_with(ws: ClientConnection, *frames: str) -> int:
    """Send *frames* on *ws*; return the close code the daemon answers with."""
    async with ws:
        for frame in frames:
            await ws.send(frame)
        with pytest.raises(ConnectionClosed):
            while True:  # a hello is acknowledged before the close
                await asyncio.wait_for(ws.recv(), timeout=5)
        assert ws.close_code is not None
        return ws.close_code


async def _unproven(harness: Harness) -> ClientConnection:
    return await connect(f"ws://127.0.0.1:{harness.daemon.port}/")


def _no_state(harness: Harness) -> bool:
    status = harness.daemon.status()
    return (status.relay_connections, status.sessions) == (0, ())


async def test_a_hello_with_a_wrong_token_mac_closes_the_connection(
    harness: Harness,
) -> None:
    opened = await _open(harness)
    hello = opened.hello("not-the-token")
    assert await _closes_with(opened.ws, Frames.encode(hello)) == 1008


async def test_a_wrong_token_mac_changes_no_state(harness: Harness) -> None:
    opened = await _open(harness)
    await _closes_with(opened.ws, Frames.encode(opened.hello("not-the-token")))
    assert _no_state(harness)
    assert harness.factory.built == []


async def test_the_hello_frame_has_no_token_field() -> None:
    assert "token" not in Hello.model_fields


async def test_a_hello_carrying_a_token_field_is_refused(harness: Harness) -> None:
    opened = await _open(harness)
    raw = json.loads(Frames.encode(opened.hello(harness.run_dir.read_token())))
    raw["token"] = harness.run_dir.read_token()
    assert await _closes_with(opened.ws, json.dumps(raw)) == 1008


async def test_a_replayed_client_mac_is_refused_on_a_fresh_connection(
    harness: Harness,
) -> None:
    token = harness.run_dir.read_token()
    first = await _open(harness)
    captured = Frames.encode(first.hello(token))
    async with first.ws:
        await first.ws.send(captured)
        await first.ws.recv()  # the daemon accepted the genuine hello
    second = await _open(harness)
    assert await _closes_with(second.ws, captured) == 1008


async def test_a_replayed_mac_registers_no_second_session(harness: Harness) -> None:
    token = harness.run_dir.read_token()
    first = await _open(harness)
    captured = Frames.encode(first.hello(token))
    async with first.ws:
        await first.ws.send(captured)
        await first.ws.recv()
    attached = len(harness.daemon.status().sessions)
    second = await _open(harness)
    await _closes_with(second.ws, captured)
    assert len(harness.daemon.status().sessions) == attached


async def test_a_client_mac_made_with_the_daemon_label_is_refused(
    harness: Harness,
) -> None:
    """Domain separation: the daemon's own proof cannot be sent back as a hello."""
    token = harness.run_dir.read_token()
    opened = await _open(harness)
    reflected = hmac.new(
        token.encode(),
        b"biffd-daemon-v1"
        + opened.challenge.client_nonce.encode()
        + opened.proof.daemon_nonce.encode(),
        hashlib.sha256,
    ).hexdigest()
    assert opened.proof.mac == reflected
    hello = opened.hello(token, mac=reflected)
    assert await _closes_with(opened.ws, Frames.encode(hello)) == 1008


async def test_the_daemons_proof_itself_is_not_a_valid_client_mac(
    harness: Harness,
) -> None:
    opened = await _open(harness)
    hello = opened.hello("x", mac=opened.proof.mac)
    assert await _closes_with(opened.ws, Frames.encode(hello)) == 1008


async def test_the_two_labels_and_the_two_nonce_orders_all_differ() -> None:
    macs = {
        Handshake.daemon_mac("t", "a" * 32, "b" * 32),
        Handshake.daemon_mac("t", "b" * 32, "a" * 32),
        Handshake.client_mac("t", "a" * 32, "b" * 32),
        Handshake.client_mac("t", "b" * 32, "a" * 32),
    }
    assert len(macs) == 4


async def test_each_connection_gets_a_fresh_daemon_nonce(harness: Harness) -> None:
    one = await _open(harness)
    two = await _open(harness)
    await one.ws.close()
    await two.ws.close()
    assert one.proof.daemon_nonce != two.proof.daemon_nonce


async def test_request_before_hello_closes_the_connection(harness: Harness) -> None:
    opened = await _open(harness)
    request = Request(id=1, method="plan", params={"message": "sneaky"})
    assert await _closes_with(opened.ws, Frames.encode(request)) == 1008


async def test_request_before_hello_changes_no_state(harness: Harness) -> None:
    opened = await _open(harness)
    request = Request(id=1, method="plan", params={"message": "sneaky"})
    await _closes_with(opened.ws, Frames.encode(request))
    assert _no_state(harness)


async def _reply(ws: ClientConnection, identifier: int) -> Reply:
    async with asyncio.timeout(5):
        while True:
            frame = Frames.decode(str(await ws.recv()))
            if isinstance(frame, Reply):
                assert frame.id == identifier
                return frame


async def test_running_mcp_channel_survives_daemon_upgrade(harness: Harness) -> None:
    opened = await _open(harness)
    ws = opened.ws
    async with ws:
        await ws.send(
            Frames.encode(opened.hello(harness.run_dir.read_token(), client="mcp"))
        )
        assert (await _reply(ws, 0)).error is None
        await ws.send(Frames.encode(Request(id=1, method="status")))
        assert "kai:" in str((await _reply(ws, 1)).result)
        await ws.send(Frames.encode(Subscribe(id=2)))
        assert (await _reply(ws, 2)).result == {"subscribed": True}
        sender = await harness.connect("s-eric", "eric")
        await sender.request("write", to="kai", message="across the upgrade")
        await ws.send(Frames.encode(Request(id=3, method="arrivals")))
        assert '"unread": 1' in json.dumps((await _reply(ws, 3)).result)
        await ws.send(Frames.encode(Request(id=4, method="read")))
        mail = await _reply(ws, 4)
        assert mail.needs_ack and "across the upgrade" in str(mail.result)
        await ws.send(Frames.encode(Ack(id=4)))
        await ws.send(Frames.encode(Request(id=5, method="read")))
        assert "across the upgrade" not in str((await _reply(ws, 5)).result)


async def test_slow_query_does_not_block_the_channel(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    prepare = RequestAnswerer.prepare

    async def stalled(
        self: RequestAnswerer, request: Request, *, query_only: bool = False
    ) -> Reply:
        if request.id == 1 and query_only:
            started.set()
            await release.wait()
        return await prepare(self, request, query_only=query_only)

    monkeypatch.setattr(RequestAnswerer, "prepare", stalled)
    opened = await _open(harness)
    ws = opened.ws
    async with ws:
        hello = opened.hello(harness.run_dir.read_token(), client="mcp")
        await ws.send(Frames.encode(hello))
        assert (await _reply(ws, 0)).error is None
        await ws.send(Frames.encode(Request(id=1, method="who")))
        await asyncio.wait_for(started.wait(), 3)
        try:
            await ws.send(Frames.encode(Request(id=2, method="status")))
            assert (await _reply(ws, 2)).error is None
        finally:
            release.set()
        assert (await _reply(ws, 1)).error is None


async def test_root_bounds_and_releases_pending_queries(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    pending = asyncio.Event()
    cleaned = asyncio.Event()
    started: set[int] = set()
    cancelled: set[int] = set()

    async def stalled(
        _self: RequestAnswerer, request: Request, *, query_only: bool = False
    ) -> Reply:
        assert query_only
        started.add(request.id)
        try:
            await pending.wait()
            raise AssertionError("unexpected release")
        finally:
            cancelled.add(request.id)
            if len(cancelled) == 16:
                cleaned.set()

    monkeypatch.setattr(RequestAnswerer, "prepare", stalled)
    opened = await _open(harness)
    ws = opened.ws
    async with ws:
        hello = opened.hello(harness.run_dir.read_token(), client="mcp")
        await ws.send(Frames.encode(hello))
        assert (await _reply(ws, 0)).error is None
        for identifier in range(1, 18):
            await ws.send(Frames.encode(Request(id=identifier, method="status")))
        refused = await _reply(ws, 17)
        assert refused.error and "too many" in refused.error.message
    await asyncio.wait_for(cleaned.wait(), timeout=3)
    assert started == cancelled == set(range(1, 17))


async def test_root_read_id_cannot_replace_an_outstanding_receipt(
    harness: Harness,
) -> None:
    opened = await _open(harness)
    ws = opened.ws
    async with ws:
        hello = opened.hello(harness.run_dir.read_token(), client="mcp")
        await ws.send(Frames.encode(hello))
        assert (await _reply(ws, 0)).error is None
        sender = await harness.connect("s-eric", "eric")
        await sender.request("write", to="kai", message="first batch")
        request = Frames.encode(Request(id=1, method="read"))
        await ws.send(request)
        assert (await _reply(ws, 1)).needs_ack
        await sender.request("write", to="kai", message="still unseen")
        await ws.send(request)
        refused = await _reply(ws, 1)
        assert refused.error and refused.error.code == ErrorCode.INVALID_PARAMS
        await ws.send(Frames.encode(Ack(id=1)))
        await ws.send(Frames.encode(Request(id=2, method="read")))
        data = str((await _reply(ws, 2)).result)
        assert "still unseen" in data and "first batch" not in data


async def test_root_cannot_change_state_without_idempotency_key(
    harness: Harness,
) -> None:
    opened = await _open(harness)
    ws = opened.ws
    async with ws:
        await ws.send(
            Frames.encode(opened.hello(harness.run_dir.read_token(), client="mcp"))
        )
        assert (await _reply(ws, 0)).error is None
        request = Request(id=1, method="plan", params={"message": "unauthorized"})
        await ws.send(Frames.encode(request))
        assert (await _reply(ws, 1)).error is not None
        await ws.send(Frames.encode(Request(id=2, method="who")))
        roster = await _reply(ws, 2)
        assert roster.error is None and "unauthorized" not in str(roster.result)


async def test_current_session_still_rejects_socket_requests(harness: Harness) -> None:
    opened = await _open(harness, "/session")
    hello = Frames.encode(opened.hello(harness.run_dir.read_token(), client="mcp"))
    status = Frames.encode(Request(id=1, method="status"))
    assert await _closes_with(opened.ws, hello, status) == 1008


async def test_ending_mcp_hello_does_not_enable_root_queries(harness: Harness) -> None:
    await harness.connect("s-kai", client="mcp")
    opened = await _open(harness)
    ws = opened.ws
    async with ws:
        hello = opened.hello(harness.run_dir.read_token(), client="mcp", ends=True)
        await ws.send(Frames.encode(hello))
        assert (await _reply(ws, 0)).error is None
        await ws.send(Frames.encode(Request(id=1, method="status")))
        with pytest.raises(ConnectionClosed):
            await asyncio.wait_for(ws.recv(), timeout=3)
        assert ws.close_code == 1008


async def test_root_rejects_query_version_change(harness: Harness) -> None:
    opened = await _open(harness)
    hello = Frames.encode(opened.hello(harness.run_dir.read_token(), client="mcp"))
    request = Request(id=1, method="status", version=PROTOCOL_VERSION + 1)
    assert await _closes_with(opened.ws, hello, Frames.encode(request)) == 1008


@pytest.mark.parametrize("client", ["hook", "plugin", "cli"])
async def test_root_queries_are_specific_to_mcp(harness: Harness, client: str) -> None:
    opened = await _open(harness)
    hello = Frames.encode(opened.hello(harness.run_dir.read_token(), client=client))
    request = Frames.encode(Request(id=1, method="status"))
    assert await _closes_with(opened.ws, hello, request) == 1008


async def test_garbage_before_hello_closes_the_connection(harness: Harness) -> None:
    opened = await _open(harness)
    assert await _closes_with(opened.ws, "{not json") == 1008


async def test_a_second_hello_closes_the_connection(harness: Harness) -> None:
    opened = await _open(harness)
    hello = Frames.encode(opened.hello(harness.run_dir.read_token()))
    assert await _closes_with(opened.ws, hello, hello) == 1008


async def test_hello_without_a_challenge_closes_the_connection(
    harness: Harness,
) -> None:
    opened = await _open(harness)
    await opened.ws.close()
    hello = opened.hello(harness.run_dir.read_token())
    assert await _closes_with(await _unproven(harness), Frames.encode(hello)) == 1008


async def test_hello_without_a_challenge_changes_no_state(harness: Harness) -> None:
    opened = await _open(harness)
    await opened.ws.close()
    hello = opened.hello(harness.run_dir.read_token())
    await _closes_with(await _unproven(harness), Frames.encode(hello))
    assert _no_state(harness)


async def test_a_second_challenge_closes_the_connection(harness: Harness) -> None:
    opened = await _open(harness)
    again = Frames.encode(Challenge.fresh())
    assert await _closes_with(opened.ws, again) == 1008


async def test_a_short_nonce_is_refused(harness: Harness) -> None:
    raw = json.dumps({"type": "challenge", "version": 1, "client_nonce": "ab"})
    assert await _closes_with(await _unproven(harness), raw) == 1008


async def test_unsupported_version_names_both_versions_and_the_fix(
    harness: Harness,
) -> None:
    opened = await _open(harness)
    hello = opened.hello(harness.run_dir.read_token(), version=PROTOCOL_VERSION + 1)
    async with opened.ws:
        await opened.ws.send(Frames.encode(hello))
        reply = Frames.decode(str(await opened.ws.recv()))
    assert isinstance(reply, Reply)
    assert reply.error is not None
    assert reply.error.code is ErrorCode.UNSUPPORTED_VERSION
    message = reply.error.message
    assert str(PROTOCOL_VERSION) in message
    assert str(PROTOCOL_VERSION + 1) in message
    assert "biff daemon serve" in message


async def test_a_version_one_client_is_refused_before_it_can_subscribe(
    harness: Harness,
) -> None:
    """Version 1 cannot decode channel_check_request: it is refused, not dropped."""
    nonce = Challenge.fresh().client_nonce

    def v1(frame: dict[str, object]) -> str:
        return json.dumps({**frame, "version": 1})

    received: list[str] = []
    ws = await _unproven(harness)
    async with ws:
        await ws.send(v1({"type": "challenge", "client_nonce": nonce}))
        with suppress(ConnectionClosed):  # the rest of a version-1 client's turn
            await ws.send(v1({"type": "subscribe", "id": 1}))
        with pytest.raises(ConnectionClosed):
            while True:
                received.append(str(await asyncio.wait_for(ws.recv(), timeout=5)))
    frames = [Frames.decode(text) for text in received]
    assert [type(frame) for frame in frames] == [Reply]
    reply = frames[0]
    assert isinstance(reply, Reply)
    assert reply.error is not None
    assert reply.error.code is ErrorCode.UNSUPPORTED_VERSION
    assert (
        f"client speaks protocol 1, biffd speaks {PROTOCOL_VERSION}"
        in reply.error.message
    )
    assert _no_state(harness)


async def test_a_refused_version_one_client_leaves_the_daemon_serving(
    harness: Harness,
) -> None:
    nonce = Challenge.fresh().client_nonce
    ws = await _unproven(harness)
    async with ws:
        challenge = {"type": "challenge", "version": 1, "client_nonce": nonce}
        await ws.send(json.dumps(challenge))
        await ws.recv()
    kai = await harness.connect("s-kai", "kai")
    assert await kai.request("status")


async def test_unsupported_version_registers_no_session(harness: Harness) -> None:
    opened = await _open(harness)
    hello = opened.hello(harness.run_dir.read_token(), version=PROTOCOL_VERSION + 1)
    async with opened.ws:
        await opened.ws.send(Frames.encode(hello))
        await opened.ws.recv()
    assert harness.daemon.status().sessions == ()


async def test_a_browser_origin_is_refused(harness: Harness) -> None:
    url = f"ws://127.0.0.1:{harness.daemon.port}/"
    with pytest.raises(Exception, match="403"):
        async with connect(url, origin=Origin("http://evil.example")):
            pass


async def test_hello_for_an_unconfigured_directory_is_refused(
    harness: Harness,
) -> None:
    with pytest.raises(DaemonError) as caught:
        await harness.connect("s-kai", "kai", cwd="/work/missing")
    assert caught.value.code is ErrorCode.BAD_HELLO


class Impostor:
    """A listener on the daemon's port that does not know the token."""

    def __init__(self, answer: str | None) -> None:
        self.received: list[str] = []
        self._answer = answer

    async def handle(self, ws: ServerConnection) -> None:
        async for raw in ws:
            self.received.append(str(raw))
            if self._answer is not None:
                await ws.send(self._answer)
            else:
                await ws.wait_closed()


def _run_dir_with_token(tmp_path: Path) -> RunDir:
    run_dir = RunDir(tmp_path / "run")
    run_dir.ensure()
    run_dir.token_path.write_text(_MARKER)
    run_dir.token_path.chmod(0o600)
    return run_dir


def _identity() -> ClientIdentity:
    return ClientIdentity(client="cli", session_id="s-kai", cwd="/work/repo")


@pytest.mark.parametrize(
    "reply",
    [
        Reply(id=0, result={}),
        Reply(id=0, result={"binding": "http://example.org"}),
        Reply(id=1, result={"binding": "ticket"}),
    ],
)
async def test_client_requires_binding_on_hello(tmp_path: Path, reply: Reply) -> None:
    run_dir = _run_dir_with_token(tmp_path)

    async def handler(ws: ServerConnection) -> None:
        challenge = Frames.decode(str(await ws.recv()))
        assert isinstance(challenge, Challenge)
        nonce = Handshake.fresh_nonce()
        mac = Handshake.daemon_mac(run_dir.read_token(), challenge.client_nonce, nonce)
        await ws.send(Frames.encode(Proof(daemon_nonce=nonce, mac=mac)))
        assert isinstance(Frames.decode(str(await ws.recv())), Hello)
        await ws.send(Frames.encode(reply))
        await ws.wait_closed()

    async with serve(handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        with pytest.raises(ConnectionLostError):
            client = await DaemonClient.connect(
                run_dir=run_dir, identity=_identity(), port=port
            )
            await client.close()


async def test_an_impostor_with_a_wrong_proof_never_receives_a_hello(
    tmp_path: Path,
) -> None:
    run_dir = _run_dir_with_token(tmp_path)
    forged = Frames.encode(Proof(daemon_nonce="cd" * 16, mac="00" * 32))
    impostor = Impostor(forged)
    async with serve(impostor.handle, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        with pytest.raises(UnprovenDaemonError, match="did not prove"):
            await DaemonClient.connect(run_dir=run_dir, identity=_identity(), port=port)
    assert len(impostor.received) == 1  # only the challenge
    assert all('"hello"' not in frame for frame in impostor.received)
    assert _MARKER not in "".join(impostor.received)


async def test_an_impostor_that_stays_silent_never_receives_a_hello(
    tmp_path: Path,
) -> None:
    run_dir = _run_dir_with_token(tmp_path)
    impostor = Impostor(None)
    async with serve(impostor.handle, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        with pytest.raises(UnprovenDaemonError, match="did not prove"):
            await DaemonClient.connect(
                run_dir=run_dir, identity=_identity(), port=port, proof_timeout=0.2
            )
    assert len(impostor.received) == 1
    assert _MARKER not in "".join(impostor.received)


async def test_an_impostor_that_echoes_the_challenge_gets_no_hello(
    tmp_path: Path,
) -> None:
    run_dir = _run_dir_with_token(tmp_path)
    received: list[str] = []

    async def echo(ws: ServerConnection) -> None:
        async for raw in ws:
            received.append(str(raw))
            challenge = Frames.decode(str(raw))
            assert isinstance(challenge, Challenge)
            nonce = challenge.client_nonce
            await ws.send(Frames.encode(Proof(daemon_nonce=nonce, mac=nonce)))

    async with serve(echo, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        with pytest.raises(UnprovenDaemonError):
            await DaemonClient.connect(run_dir=run_dir, identity=_identity(), port=port)
    assert len(received) == 1


async def test_a_relaying_impostor_learns_no_token_and_no_reusable_credential(
    harness: Harness,
) -> None:
    """The impostor forwards the victim's challenge to the real daemon.

    The real daemon's proof is genuine, so the victim answers with a hello.
    What the impostor holds then is a MAC bound to that connection's two
    nonces: not the token, and refused on any other connection.
    """
    seen: list[str] = []

    async def relay(victim: ServerConnection) -> None:
        upstream = await connect(f"ws://127.0.0.1:{harness.daemon.port}/")
        async for raw in victim:
            seen.append(str(raw))
            await upstream.send(str(raw))
            await victim.send(str(await upstream.recv()))
        await upstream.close()

    # The victim reads the real token file; the impostor sits on the port.
    async with serve(relay, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        victim = await DaemonClient.connect(
            run_dir=harness.run_dir, identity=_identity(), port=port
        )
        await victim.close()
    token = harness.run_dir.read_token()
    assert len(seen) == 2  # challenge, hello
    assert token not in "".join(seen)
    hello = Frames.decode(seen[1])
    assert isinstance(hello, Hello)
    replay = await _open(harness)
    assert await _closes_with(replay.ws, seen[1]) == 1008
    assert hello.mac != Handshake.client_mac(token, "0" * 32, "0" * 32)


async def test_a_hello_for_an_impostors_own_nonce_is_useless_to_the_real_daemon(
    harness: Harness,
) -> None:
    """A MAC bound to a daemon nonce the real daemon never issued is refused."""
    token = harness.run_dir.read_token()
    opened = await _open(harness)
    own_nonce = "ef" * 16
    mac = Handshake.client_mac(token, own_nonce, opened.challenge.client_nonce)
    hello = opened.hello(token, mac=mac)
    assert await _closes_with(opened.ws, Frames.encode(hello)) == 1008


async def test_a_hello_of_another_version_is_named_even_if_its_shape_changed(
    harness: Harness,
) -> None:
    opened = await _open(harness)
    raw = json.loads(Frames.encode(opened.hello(harness.run_dir.read_token())))
    raw["version"] = PROTOCOL_VERSION + 1
    raw["a_field_version_two_added"] = True
    async with opened.ws:
        await opened.ws.send(json.dumps(raw))
        reply = Frames.decode(str(await opened.ws.recv()))
    assert isinstance(reply, Reply)
    assert reply.error is not None
    assert reply.error.code is ErrorCode.UNSUPPORTED_VERSION
    assert str(PROTOCOL_VERSION + 1) in reply.error.message


async def test_a_challenge_of_another_version_is_named_even_if_its_shape_changed(
    harness: Harness,
) -> None:
    raw = {"type": "challenge", "version": PROTOCOL_VERSION + 1, "novel": "x"}
    async with await _unproven(harness) as ws:
        await ws.send(json.dumps(raw))
        reply = Frames.decode(str(await ws.recv()))
    assert isinstance(reply, Reply)
    assert reply.error is not None
    assert reply.error.code is ErrorCode.UNSUPPORTED_VERSION
    assert "biff daemon serve" in reply.error.message


async def test_a_refused_hello_is_logged_with_the_peer_and_the_reason(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    opened = await _open(harness)
    with caplog.at_level(logging.WARNING, logger="biff.daemon.operations.connection"):
        await _closes_with(opened.ws, Frames.encode(opened.hello("not-the-token")))
    messages = [r.getMessage() for r in caplog.records]
    assert any("127.0.0.1" in m and "MAC" in m for m in messages)


async def test_a_bad_first_frame_is_logged_with_the_peer_and_the_reason(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="biff.daemon.operations.connection"):
        await _closes_with(await _unproven(harness), "{not json")
    messages = [r.getMessage() for r in caplog.records]
    assert any("127.0.0.1" in m and "expected a challenge" in m for m in messages)


async def test_a_client_that_leaves_before_the_proof_is_logged_and_registers_nothing(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    ws = await _unproven(harness)
    with caplog.at_level(logging.WARNING, logger="biff.daemon.operations.connection"):
        await ws.send(Frames.encode(Challenge.fresh()))
        await ws.close()
        await asyncio.sleep(0.2)
    assert _no_state(harness)
    assert any("left" in r.getMessage() for r in caplog.records)


class _ScriptedWire:
    """The frames a client sends, in order, and the frames the daemon answers."""

    def __init__(self, *incoming: str, open_for_send: bool = True) -> None:
        self._incoming = list(incoming)
        self._open = open_for_send
        self.sent: list[object] = []

    async def receive(self) -> str:
        return self._incoming.pop(0)

    async def send(self, frame: object) -> bool:
        self.sent.append(frame)
        return self._open

    def wire(self) -> Wire:
        return cast("Wire", self)


def _handshake() -> ServerHandshake:
    # Every refusal below happens before the session table is reached.
    return ServerHandshake("t" * 64, cast("DaemonCore", None))


async def test_a_challenge_of_another_protocol_version_is_told_the_versions() -> None:
    other = json.dumps({"version": PROTOCOL_VERSION + 1, "type": "challenge"})
    scripted = _ScriptedWire(other)

    with pytest.raises(HandshakeRefusedError):
        await _handshake().authenticate(scripted.wire())

    (reply,) = scripted.sent
    assert isinstance(reply, Reply)
    assert reply.error is not None
    assert reply.error.code is ErrorCode.UNSUPPORTED_VERSION


async def test_a_hello_with_a_wrong_mac_is_refused_without_a_reply() -> None:
    challenge = Challenge.fresh()
    forged = Hello.model_validate(
        {
            "mac": "0" * 64,
            "client": "cli",
            "session_id": "s-kai",
            "main_agent_id": "m1",
            "cwd": "/work/repo",
            "user": "kai",
        }
    )
    scripted = _ScriptedWire(Frames.encode(challenge), Frames.encode(forged))

    with pytest.raises(HandshakeRefusedError, match="MAC"):
        await _handshake().authenticate(scripted.wire())

    assert [type(frame) for frame in scripted.sent] == [Proof]


async def test_a_client_that_leaves_before_the_proof_is_refused() -> None:
    scripted = _ScriptedWire(Frames.encode(Challenge.fresh()), open_for_send=False)

    with pytest.raises(HandshakeRefusedError, match="before the proof"):
        await _handshake().authenticate(scripted.wire())


async def test_something_other_than_a_challenge_is_refused() -> None:
    scripted = _ScriptedWire("not json")

    with pytest.raises(HandshakeRefusedError, match="expected a challenge"):
        await _handshake().authenticate(scripted.wire())
