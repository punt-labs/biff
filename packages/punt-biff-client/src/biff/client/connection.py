"""A client's connection to biffd: hello, requests, replies and events."""

from __future__ import annotations

import asyncio
import itertools
import logging
import os
from contextlib import suppress
from functools import partial
from typing import TYPE_CHECKING, Final, Self, final

from websockets.exceptions import ConnectionClosed, InvalidHandshake

from biff.client.environment import ClientEnvironment
from biff.client.errors import (
    ConnectionLostError,
    DaemonError,
    DaemonUnreachableError,
    UnprovenDaemonError,
)
from biff.client.held_reply import HeldReply
from biff.client.notices.stream import NoticeStream, SessionConnect
from biff.client.rest.session import RestSession, reply_timeout
from biff.wire.frame_base import MAX_FRAME_BYTES, PROTOCOL_VERSION
from biff.wire.frame_client import Hello, Request, Subscribe
from biff.wire.frame_proof import Challenge, Handshake, Proof
from biff.wire.frame_reply import ErrorCode, Reply
from biff.wire.frames import AnyFrame, Event, FrameError, Frames

if TYPE_CHECKING:
    from collections.abc import Coroutine

    from pydantic import JsonValue
    from websockets.asyncio.client import ClientConnection

    from biff.client.identity import ClientIdentity
    from biff.client.run_dir_port import RunFiles

__all__ = ["DaemonClient"]

logger = logging.getLogger(__name__)

_LOOPBACK: Final = "127.0.0.1"
_HANDSHAKE_TIMEOUT_SECONDS: Final = 5.0
# The daemon can spend ten seconds attaching to the relay after authentication.
_ATTACH_REPLY_SECONDS: Final = 12.0
_VERSION_FIX: Final = (
    "stop the running `biff daemon serve` and start it again, or upgrade biff"
)


@final
class DaemonDialer:
    """Opens a socket to biffd, checks its proof of the token and says hello."""

    __slots__ = ("_hello_timeout", "_identity", "_port", "_proof_timeout", "_run_dir")

    _run_dir: RunFiles
    _identity: ClientIdentity
    _port: int | None
    _proof_timeout: float
    _hello_timeout: float

    def __new__(
        cls,
        run_dir: RunFiles,
        identity: ClientIdentity,
        port: int | None,
        proof_timeout: float | None,
    ) -> Self:
        """Dial the daemon of *run_dir* on *port* (its recorded one when ``None``)."""
        self = super().__new__(cls)
        self._run_dir = run_dir
        self._identity = identity
        self._port = port
        self._proof_timeout = (
            _HANDSHAKE_TIMEOUT_SECONDS if proof_timeout is None else proof_timeout
        )
        self._hello_timeout = (
            _ATTACH_REPLY_SECONDS if proof_timeout is None else proof_timeout
        )
        return self

    async def open(self) -> tuple[ClientConnection, str, RestSession]:
        """Return the open socket, relay seed and negotiated command transport.

        Raises:
            FileNotFoundError: No daemon has created a token.
            PermissionError: The run directory or token file is not private.
            ValueError: The token file does not hold a token.
            DaemonUnreachableError: Nothing answers on the port, or the port
                file is corrupt.
            UnprovenDaemonError: The listener did not prove it holds the token.
            ConnectionLostError: The daemon closed the connection, or did not
                answer the hello in time.
            DaemonError: The daemon refused the hello.
        """
        token = self._run_dir.read_token()
        bound = self._bound_port()
        ws = await self._connect(bound)
        try:
            mac = await self._handshake(ws, token, bound, self._proof_timeout)
            hello = self._identity.hello(mac)
            seeded, rest = await self._say_hello(ws, hello, bound, self._hello_timeout)
        except BaseException:
            # Any exit, a cancellation included, that does not hand the socket to
            # a client closes it: the daemon may already have attached the session.
            await ws.close()
            raise
        return ws, seeded, rest

    def _bound_port(self) -> int:
        """Return the port to dial: the one given, else the daemon's recorded one."""
        if self._port is not None:
            return self._port
        try:
            return self._run_dir.read_port()
        except ValueError as exc:
            msg = f"{exc}; remove it and start biffd with: biff daemon serve"
            raise DaemonUnreachableError(msg) from exc

    @staticmethod
    async def _say_hello(
        ws: ClientConnection, hello: Hello, port: int, timeout: float
    ) -> tuple[str, RestSession]:
        """Send *hello* and read the relay seed and required binding.

        The caller closes *ws*.
        """
        try:
            await ws.send(Frames.encode(hello))
            frame = DaemonDialer._decode(
                await asyncio.wait_for(ws.recv(), timeout=timeout)
            )
        except TimeoutError as exc:
            msg = (
                f"biffd did not answer the hello within {timeout:g}s; check "
                f"it with: curl -s http://{_LOOPBACK}:{port}/health"
            )
            raise ConnectionLostError(msg) from exc
        except ConnectionClosed as exc:
            raise ConnectionLostError(DaemonDialer.why(exc)) from exc
        except (FrameError, UnicodeDecodeError) as exc:
            msg = "biffd sent an unreadable reply to the hello"
            raise ConnectionLostError(msg) from exc
        if not isinstance(frame, Reply):
            msg = f"biffd answered hello with a {frame.type} frame"
            raise ConnectionLostError(msg)
        if frame.error is not None:
            raise DaemonError(frame.error.code, frame.error.message)
        result = frame.result
        seeded = result.get("relay_seed") if isinstance(result, dict) else None
        seed = seeded if isinstance(seeded, str) else ""
        return seed, RestSession.negotiated(port, frame)

    @staticmethod
    async def _connect(port: int) -> ClientConnection:
        """Open the WebSocket, telling a missing daemon from a wrong listener."""
        if type(port) is not int or not 1 <= port <= 65535:
            msg = "invalid biffd loopback port"
            raise DaemonUnreachableError(msg)
        try:
            # proxy=None: the daemon is on this machine, never behind a proxy that
            # the environment's HTTP_PROXY or WS_PROXY would otherwise name.
            return await SessionConnect(
                f"ws://{_LOOPBACK}:{port}/session",
                open_timeout=_HANDSHAKE_TIMEOUT_SECONDS,
                max_size=MAX_FRAME_BYTES,
                proxy=None,
            )
        except InvalidHandshake as exc:
            msg = (
                f"the listener on {_LOOPBACK}:{port} is not biffd (it did not "
                "complete a WebSocket handshake); no credential was sent"
            )
            raise UnprovenDaemonError(msg) from exc
        except (OSError, TimeoutError) as exc:
            msg = (
                f"biffd is not answering on {_LOOPBACK}:{port}; start it with: "
                "biff daemon serve"
            )
            raise DaemonUnreachableError(msg) from exc

    @staticmethod
    def _decode(raw: str | bytes) -> AnyFrame:
        """Decode a frame from the daemon, naming a protocol version mismatch.

        Raises:
            DaemonError: The daemon speaks another protocol version, whatever
                shape its frame has.
            FrameError: The frame is not valid.
            UnicodeDecodeError: A binary frame is not UTF-8.
        """
        text = raw if isinstance(raw, str) else raw.decode()
        version = Frames.version_of(text)
        if version is not None and version != PROTOCOL_VERSION:
            msg = (
                f"biffd speaks protocol {version}, this client speaks "
                f"{PROTOCOL_VERSION}; {_VERSION_FIX}"
            )
            raise DaemonError(ErrorCode.UNSUPPORTED_VERSION, msg)
        return Frames.decode(text)

    @staticmethod
    def why(exc: ConnectionClosed) -> str:
        """Describe a close with its code and reason."""
        if exc.rcvd is None:
            return "biffd closed the connection without a close frame"
        return DaemonDialer.closed_text(exc.rcvd.code, exc.rcvd.reason)

    @staticmethod
    def closed_text(code: int | None, reason: str | None) -> str:
        why = ClientEnvironment.without_secrets(reason or "no reason given", os.environ)
        return f"biffd closed the connection (code {code}: {why})"

    @staticmethod
    async def _handshake(
        ws: ClientConnection, token: str, port: int, timeout: float
    ) -> str:
        """Verify the daemon's proof of *token*; return the MAC for the hello.

        Raises unless the peer proves it holds *token*; the caller closes *ws*.
        Only a MAC bound to this connection's two nonces leaves the process.
        """
        challenge = Challenge.fresh()
        failure = (
            f"the listener on {_LOOPBACK}:{port} did not prove it is biffd; no "
            "credential was sent. See what owns the port with: "
            f"lsof -nP -iTCP:{port} -sTCP:LISTEN"
        )
        try:
            await ws.send(Frames.encode(challenge))
            proof = DaemonDialer._decode(
                await asyncio.wait_for(ws.recv(), timeout=timeout)
            )
        except (TimeoutError, ConnectionClosed, FrameError, UnicodeDecodeError) as exc:
            raise UnprovenDaemonError(failure) from exc
        if isinstance(proof, Reply) and proof.error is not None:
            raise DaemonError(proof.error.code, proof.error.message)
        if not isinstance(proof, Proof) or not proof.valid_for(challenge, token):
            raise UnprovenDaemonError(failure)
        return Handshake.client_mac(token, proof.daemon_nonce, challenge.client_nonce)


@final
class DaemonClient:
    """One connection to the daemon, bound to the session its hello named."""

    REQUEST_TIMEOUT_SECONDS: Final = 10.0
    """What an ordinary request waits for its reply, unless the caller says."""

    __slots__ = (
        "_events",
        "_ids",
        "_lost",
        "_pending",
        "_reader",
        "_relay_seed",
        "_request_timeout",
        "_rest",
        "_ws",
    )

    _ws: ClientConnection
    _ids: itertools.count[int]
    _pending: dict[int, asyncio.Future[Reply]]
    _events: asyncio.Queue[Event | None]
    _reader: asyncio.Task[None]
    _lost: str
    _request_timeout: float
    _rest: RestSession
    # What biffd's environment seeded, as it said in its hello reply.
    _relay_seed: str

    def __new__(
        cls,
        ws: ClientConnection,
        request_timeout: float,
        relay_seed: str,
        rest: RestSession,
    ) -> Self:
        """Wrap *ws*, an open connection whose hello the daemon accepted."""
        self = super().__new__(cls)
        self._ws = ws
        self._ids = itertools.count(1)
        self._pending = {}
        self._events = asyncio.Queue()
        self._lost = ""
        self._request_timeout = request_timeout
        self._relay_seed = relay_seed
        self._rest = rest
        self._reader = asyncio.create_task(self._read())
        return self

    @classmethod
    async def connect(
        cls,
        *,
        run_dir: RunFiles,
        identity: ClientIdentity,
        port: int | None = None,
        proof_timeout: float | None = None,
        request_timeout: float = REQUEST_TIMEOUT_SECONDS,
    ) -> Self:
        """Open a connection, check the daemon's proof of the token, say hello.

        *port* defaults to the one the running daemon recorded, or 8424.  The
        token never crosses the wire.  The hello carries a MAC bound to both
        handshake nonces, sent only after the listener proves it holds the token,
        so a process that merely bound the port gets nothing it can reuse.
        An explicit *proof_timeout* bounds both proof and hello. By default the
        proof has five seconds and the relay-dependent hello has twelve;
        *request_timeout* bounds each later request.

        Raises:
            FileNotFoundError: No daemon has created a token.
            PermissionError: The run directory or token file is not private.
            ValueError: The token file does not hold a token.
            DaemonUnreachableError: Nothing answers on the port, or the port
                file is corrupt.
            UnprovenDaemonError: The listener did not prove it holds the token.
            ConnectionLostError: The daemon closed the connection, or did not
                answer the hello in time.
            DaemonError: The daemon refused the hello: this process's
                ``BIFF_RELAY_*`` settings differ from the ones biffd was started
                with, or it speaks another protocol version.
        """
        dialer = DaemonDialer(run_dir, identity, port, proof_timeout)
        ws, seeded, rest = await dialer.open()
        return cls(ws, request_timeout, seeded, rest)

    @property
    def relay_seed(self) -> str:
        """Say which relay settings biffd was started with, and its relay's host.

        Empty from a biffd that does not say.  It names variables, never values.
        """
        return self._relay_seed

    @property
    def pending_events(self) -> int:
        """The number of received events no one has read yet."""
        return self._events.qsize() - (1 if self._lost else 0)

    async def request(
        self, method: str, *, idempotency_key: JsonValue = None, **params: JsonValue
    ) -> JsonValue:
        """Run *method* and confirm its result at once.

        Choose a unique string *idempotency_key* before a write to retry a lost
        reply. Reuse the key only for the same operation in the same session run
        within the daemon's retry window. Omit it for a fresh UUID per call.
        """
        return await self.request_within(
            self._request_timeout, method, idempotency_key=idempotency_key, **params
        )

    async def request_within(
        self,
        deadline: float,
        method: str,
        /,
        *,
        idempotency_key: JsonValue = None,
        **params: JsonValue,
    ) -> JsonValue:
        """Run *method* like :meth:`request`, waiting up to *deadline* seconds.

        For a method that answers only after it has waited on something itself
        (a channel check waits for the session's acknowledgement), so the
        request timeout would end the call before the daemon replies.  The
        deadline and the method are positional-only. Only ``idempotency_key``
        is reserved; a ``seconds`` parameter reaches the method.
        """
        try:
            async with asyncio.timeout(deadline):
                held = await self._hold(method, params, deadline, idempotency_key)
                await held.confirm()
                return held.result
        except TimeoutError as exc:
            raise reply_timeout(method, deadline) from exc

    async def request_held(
        self, method: str, *, idempotency_key: JsonValue = None, **params: JsonValue
    ) -> HeldReply:
        """Run *method* and return its result with the confirmation still unsent.

        A caller that must use the result before the daemon may count it
        delivered (mail marked read) confirms it afterwards with
        :meth:`HeldReply.confirm`.  A reply never confirmed leaves its effect
        undone, so a result that cannot be shown loses nothing.

        Raises:
            DaemonError: The daemon refused the request.
            RequestTimeoutError: No reply arrived within the request timeout.
            ConnectionLostError: The connection closed before the reply arrived.
        """
        return await self._hold(method, params, self._request_timeout, idempotency_key)

    async def _hold(
        self,
        method: str,
        params: dict[str, JsonValue],
        seconds: float,
        idempotency_key: JsonValue,
    ) -> HeldReply:
        self._require_open()
        if idempotency_key is not None and not isinstance(idempotency_key, str):
            msg = "biffd idempotency key must be a string"
            raise ValueError(msg)
        frame = Request(id=next(self._ids), method=method, params=params)
        reply = await self._rest_call(
            self._rest.command(frame, idempotency_key), method, seconds
        )
        if reply.error is not None:
            raise DaemonError(reply.error.code, reply.error.message)
        confirm = partial(self._confirm, reply.id) if reply.needs_ack else None
        return HeldReply(reply.result, confirm)

    async def watch(self, *, client_id: str | None = None) -> NoticeStream:
        """Reuse *client_id* across reconnects, or default to this connection's ID."""
        self._require_open()
        return await NoticeStream.open(self._rest, self._request_timeout, client_id)

    async def subscribe(self) -> None:
        """Ask for the arrival subscription; read it with :meth:`next_event`.

        Raises:
            DaemonError: The daemon refused: this connection is already
                subscribed, or its run was replaced.
            RequestTimeoutError: The daemon did not answer in time.
            ConnectionLostError: The connection closed.
        """
        self._require_open()
        reply = await self._subscribe()
        if reply.error is not None:
            raise DaemonError(reply.error.code, reply.error.message)

    async def next_event(self) -> Event:
        """Return the next event, waiting for one.

        Raises:
            ConnectionLostError: The connection closed and no event is left.
        """
        item = await self._events.get()
        if item is None:
            self._events.put_nowait(None)  # wake every later caller too
            raise ConnectionLostError(self._lost)
        return item

    async def close(self) -> None:
        """Close the connection; the daemon detaches the session, not ends it."""
        await self._ws.close()
        await asyncio.shield(self._reader)

    async def _confirm(self, request_id: int) -> None:
        """Tell the daemon the reply arrived; a lost ack costs a duplicate, not mail."""
        self._require_open()
        await self._rest_call(
            self._rest.confirm(request_id), "ack", self._request_timeout
        )

    async def _rest_call[T](
        self, operation: Coroutine[object, object, T], what: str, timeout: float
    ) -> T:
        """Bound even a long-running job by the lifetime of its session."""
        task = asyncio.create_task(operation)
        try:
            done, _ = await asyncio.wait(
                (task, self._reader),
                timeout=timeout,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if task in done:
                return task.result()
            self._require_open()
            raise reply_timeout(what, timeout)
        except ConnectionLostError:
            await self.close()
            raise
        finally:
            if not task.done():
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

    async def _subscribe(self) -> Reply:
        """Send only the subscription over the session WebSocket."""
        request_id = next(self._ids)
        waiter: asyncio.Future[Reply] = asyncio.get_running_loop().create_future()
        self._pending[request_id] = waiter
        try:
            try:
                await self._ws.send(Frames.encode(Subscribe(id=request_id)))
            except ConnectionClosed as exc:
                raise ConnectionLostError(DaemonDialer.why(exc)) from exc
            # The reader may have stopped while the frame was sent, after it
            # failed the waiters that existed then.
            self._require_open()
            return await asyncio.wait_for(waiter, timeout=self._request_timeout)
        except TimeoutError:
            raise reply_timeout("subscribe", self._request_timeout) from None
        finally:
            self._pending.pop(request_id, None)

    def _require_open(self) -> None:
        if self._lost:
            raise ConnectionLostError(self._lost)
        if self._ws.close_code is not None:
            reason = DaemonDialer.closed_text(
                self._ws.close_code, self._ws.close_reason
            )
            raise ConnectionLostError(reason)

    async def _read(self) -> None:
        """Route replies to their waiters and events to the queue."""
        reason = ""
        try:
            async for raw in self._ws:
                frame = Frames.decode(raw if isinstance(raw, str) else raw.decode())
                if isinstance(frame, Reply):
                    waiter = self._pending.pop(frame.id, None)
                    if waiter is None:
                        logger.warning(
                            "reply for unknown request id %d (answered after it "
                            "was abandoned, or never asked)",
                            frame.id,
                        )
                    elif not waiter.done():
                        waiter.set_result(frame)
                elif isinstance(frame, Event):
                    self._events.put_nowait(frame)
                else:
                    logger.warning("ignoring a %s frame from biffd", frame.type)
            reason = DaemonDialer.closed_text(
                self._ws.close_code, self._ws.close_reason
            )
        except ConnectionClosed as exc:
            reason = DaemonDialer.why(exc)
        except (FrameError, UnicodeDecodeError) as exc:
            reason = f"biffd sent a frame this client cannot read ({exc})"
            logger.warning("%s", reason)
        finally:
            await self._lose(reason or "biffd closed the connection")

    async def _lose(self, reason: str) -> None:
        """Record the loss, fail what waits, and close the socket."""
        self._lost = reason
        lost = ConnectionLostError(reason)
        for waiter in self._pending.values():
            if not waiter.done():
                waiter.set_exception(lost)
        self._pending.clear()
        self._events.put_nowait(None)
        await self._rest.close()
        await asyncio.shield(self._ws.close())
