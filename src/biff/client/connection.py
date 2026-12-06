"""A client's connection to biffd: hello, requests, replies and events."""

from __future__ import annotations

import asyncio
import itertools
import logging
import os
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Final, Self, final

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake

from biff.client.environment import ClientEnvironment
from biff.client.held_reply import HeldReply
from biff.frame_ack import Ack
from biff.frame_base import MAX_FRAME_BYTES, PROTOCOL_VERSION
from biff.frame_client import ClientType, Hello, Request, Subscribe
from biff.frame_proof import Challenge, Handshake, Proof
from biff.frame_reply import ErrorCode, Reply
from biff.frames import AnyFrame, Event, FrameError, Frames
from biff.log_hint import LOG_HINT

if TYPE_CHECKING:
    from collections.abc import Callable

    from pydantic import JsonValue

    from biff.run_dir import RunDir

__all__ = [
    "ClientIdentity",
    "ConnectionLostError",
    "DaemonClient",
    "DaemonError",
    "DaemonUnreachableError",
    "RequestTimeoutError",
    "UnprovenDaemonError",
]

logger = logging.getLogger(__name__)

_LOOPBACK: Final = "127.0.0.1"
_OPEN_TIMEOUT_SECONDS: Final = 1.0
_HANDSHAKE_TIMEOUT_SECONDS: Final = 5.0
_REQUEST_TIMEOUT_SECONDS: Final = 10.0
_VERSION_FIX: Final = (
    "stop the running `biff daemon serve` and start it again, or upgrade biff"
)


@dataclass(frozen=True)
class ClientIdentity:
    """Who a client is and where it runs: the caller facts of a hello."""

    client: ClientType
    session_id: str
    cwd: str
    main_agent_id: str = ""
    user: str = ""
    ends: bool = False

    def hello(self, mac: str) -> Hello:
        """Return the hello that carries *mac* and these caller facts.

        Raises:
            ValueError: A caller fact is not one a hello accepts.
        """
        return Hello(
            mac=mac,
            client=self.client,
            session_id=self.session_id,
            main_agent_id=self.main_agent_id,
            cwd=self.cwd,
            user=ClientEnvironment.user(self.user, os.environ),
            ends=self.ends,
            relay=ClientEnvironment.relay_seed(os.environ).to_wire(),
        )


# Not frozen: raising sets ``__traceback__``, which a frozen dataclass rejects.
@dataclass(eq=False)
class DaemonError(Exception):
    """The daemon refused a frame; ``code`` says why."""

    code: ErrorCode
    message: str

    def __post_init__(self) -> None:
        """Mask this process's relay secrets in the daemon's message."""
        self.message = ClientEnvironment.without_secrets(self.message, os.environ)

    def __str__(self) -> str:
        """Return the daemon's message."""
        return self.message

    @staticmethod
    def loggable(exc: BaseException) -> str:
        """Say why *exc* ended a call, in words a log may carry.

        biffd's message can name another user (the owner of a session), so a
        refusal is given as its error code; a failure made in this process,
        which biffd never saw, is given in full.
        """
        if isinstance(exc, DaemonError):
            return f"biffd answered {exc.code.value}"
        return f"{type(exc).__name__}: {exc}"

    @staticmethod
    def traceable(exc: BaseException) -> BaseException | None:
        """Return *exc* for a log's traceback, or ``None`` for biffd's refusal.

        A refusal's traceback prints biffd's message, which the log must not carry.
        """
        return None if isinstance(exc, DaemonError) else exc


class UnprovenDaemonError(ConnectionError):
    """The listener did not prove it holds the biffd token; no credential was sent."""


class DaemonUnreachableError(ConnectionError):
    """Nothing answers where biffd should be, or its port record is unusable."""


class ConnectionLostError(ConnectionError):
    """The daemon closed the connection, or answered with something unreadable."""


class RequestTimeoutError(TimeoutError):
    """The daemon did not answer a request in time."""


@final
class DaemonClient:
    """One connection to the daemon, bound to the session its hello named."""

    __slots__ = (
        "_events",
        "_ids",
        "_lost",
        "_pending",
        "_reader",
        "_relay_seed",
        "_request_timeout",
        "_ws",
    )

    _ws: ClientConnection
    _ids: itertools.count[int]
    _pending: dict[int, asyncio.Future[Reply]]
    _events: asyncio.Queue[Event | None]
    _reader: asyncio.Task[None]
    _lost: str
    _request_timeout: float
    # What biffd's environment seeded, as it said in its hello reply.
    _relay_seed: str

    def __new__(
        cls, ws: ClientConnection, request_timeout: float, relay_seed: str = ""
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
        self._reader = asyncio.create_task(self._read())
        return self

    @classmethod
    async def connect(
        cls,
        *,
        run_dir: RunDir,
        identity: ClientIdentity,
        port: int | None = None,
        proof_timeout: float = _HANDSHAKE_TIMEOUT_SECONDS,
        request_timeout: float = _REQUEST_TIMEOUT_SECONDS,
    ) -> Self:
        """Open a connection, check the daemon's proof of the token, say hello.

        *port* defaults to the one the running daemon recorded, or 8424.  The
        token never crosses the wire.  The hello carries a MAC bound to both
        handshake nonces, sent only after the listener proves it holds the token,
        so a process that merely bound the port gets nothing it can reuse.
        *proof_timeout* bounds the proof and the hello's reply;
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
        token = run_dir.read_token()
        bound = cls._port(run_dir, port)
        ws = await cls._open(bound)
        try:
            mac = await cls._handshake(ws, token, bound, proof_timeout)
            hello = identity.hello(mac)
            seeded = await cls._say_hello(ws, hello, bound, proof_timeout)
        except BaseException:
            # Any exit, a cancellation included, that does not hand the socket to
            # a client closes it: the daemon may already have attached the session.
            await ws.close()
            raise
        return cls(ws, request_timeout, seeded)

    @classmethod
    async def _say_hello(
        cls, ws: ClientConnection, hello: Hello, port: int, timeout: float
    ) -> str:
        """Send *hello*, read the reply, and return what biffd says it was seeded with.

        The caller closes *ws*.
        """
        try:
            await ws.send(Frames.encode(hello))
            frame = cls._decode(await asyncio.wait_for(ws.recv(), timeout=timeout))
        except TimeoutError as exc:
            msg = (
                f"biffd did not answer the hello within {timeout:g}s; check "
                f"it with: curl -s http://{_LOOPBACK}:{port}/health"
            )
            raise ConnectionLostError(msg) from exc
        except ConnectionClosed as exc:
            raise ConnectionLostError(cls._why(exc)) from exc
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
        return seeded if isinstance(seeded, str) else ""

    @property
    def relay_seed(self) -> str:
        """Say which relay settings biffd was started with, and its relay's host.

        Empty from a biffd that does not say.  It names variables, never values.
        """
        return self._relay_seed

    @staticmethod
    def _port(run_dir: RunDir, port: int | None) -> int:
        """Return the port to dial: *port*, else the daemon's recorded one."""
        if port is not None:
            return port
        try:
            return run_dir.read_port()
        except ValueError as exc:
            msg = f"{exc}; remove it and start biffd with: biff daemon serve"
            raise DaemonUnreachableError(msg) from exc

    @staticmethod
    async def _open(port: int) -> ClientConnection:
        """Open the WebSocket, telling a missing daemon from a wrong listener."""
        try:
            # proxy=None: the daemon is on this machine, never behind a proxy that
            # the environment's HTTP_PROXY or WS_PROXY would otherwise name.
            return await connect(
                f"ws://{_LOOPBACK}:{port}/",
                open_timeout=_OPEN_TIMEOUT_SECONDS,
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
    def _why(exc: ConnectionClosed) -> str:
        """Describe a close with its code and reason."""
        if exc.rcvd is None:
            return "biffd closed the connection without a close frame"
        return DaemonClient._closed_text(exc.rcvd.code, exc.rcvd.reason)

    @staticmethod
    def _closed_text(code: int | None, reason: str | None) -> str:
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
            proof = DaemonClient._decode(
                await asyncio.wait_for(ws.recv(), timeout=timeout)
            )
        except (TimeoutError, ConnectionClosed, FrameError, UnicodeDecodeError) as exc:
            raise UnprovenDaemonError(failure) from exc
        if isinstance(proof, Reply) and proof.error is not None:
            raise DaemonError(proof.error.code, proof.error.message)
        if not isinstance(proof, Proof) or not proof.valid_for(challenge, token):
            raise UnprovenDaemonError(failure)
        return Handshake.client_mac(token, proof.daemon_nonce, challenge.client_nonce)

    @property
    def pending_events(self) -> int:
        """The number of received events no one has read yet."""
        return self._events.qsize() - (1 if self._lost else 0)

    async def request(self, method: str, **params: JsonValue) -> JsonValue:
        """Run *method*, confirm its result at once, and return it (see below)."""
        held = await self._hold(method, params)
        await held.confirm()
        return held.result

    async def request_within(
        self, deadline: float, method: str, /, **params: JsonValue
    ) -> JsonValue:
        """Run *method* like :meth:`request`, waiting up to *deadline* seconds.

        For a method that answers only after it has waited on something itself
        (a channel check waits for the session's acknowledgement), so the
        request timeout would end the call before the daemon replies.  The
        deadline and the method are positional-only, so every keyword reaches
        the method, a ``seconds`` parameter included.
        """
        held = await self._hold(method, params, deadline)
        await held.confirm()
        return held.result

    async def request_held(self, method: str, **params: JsonValue) -> HeldReply:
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
        return await self._hold(method, params)

    async def _hold(
        self,
        method: str,
        params: dict[str, JsonValue],
        seconds: float | None = None,
    ) -> HeldReply:
        reply = await self._roundtrip(
            lambda i: Request(id=i, method=method, params=params), method, seconds
        )
        if reply.error is not None:
            raise DaemonError(reply.error.code, reply.error.message)
        confirm = partial(self._confirm, reply.id) if reply.needs_ack else None
        return HeldReply(reply.result, confirm)

    async def subscribe(self) -> None:
        """Ask for the arrival subscription; read it with :meth:`next_event`.

        Raises:
            DaemonError: The daemon refused: this connection is already
                subscribed, or its run was replaced.
            RequestTimeoutError: The daemon did not answer in time.
            ConnectionLostError: The connection closed.
        """
        reply = await self._roundtrip(lambda i: Subscribe(id=i), "subscribe")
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
        await asyncio.gather(self._reader, return_exceptions=True)

    async def _confirm(self, request_id: int) -> None:
        """Tell the daemon the reply arrived; a lost ack costs a duplicate, not mail."""
        try:
            await self._ws.send(Frames.encode(Ack(id=request_id)))
        except ConnectionClosed:
            logger.warning("reply %d not confirmed; the daemon resends", request_id)

    async def _roundtrip(
        self,
        build: Callable[[int], Request | Subscribe],
        what: str,
        seconds: float | None = None,
    ) -> Reply:
        """Send the frame *build* makes and wait up to *seconds* for its reply."""
        timeout = self._request_timeout if seconds is None else seconds
        self._require_open()
        request_id = next(self._ids)
        waiter: asyncio.Future[Reply] = asyncio.get_running_loop().create_future()
        self._pending[request_id] = waiter
        try:
            try:
                await self._ws.send(Frames.encode(build(request_id)))
            except ConnectionClosed as exc:
                raise ConnectionLostError(self._why(exc)) from exc
            # The reader may have stopped while the frame was sent, after it
            # failed the waiters that existed then.
            self._require_open()
            return await asyncio.wait_for(waiter, timeout=timeout)
        except TimeoutError:
            msg = (
                f"{what} got no reply from biffd within {timeout:g}s; "
                f"it may be stuck on a slow relay ({LOG_HINT})"
            )
            raise RequestTimeoutError(msg) from None
        finally:
            self._pending.pop(request_id, None)

    def _require_open(self) -> None:
        if self._lost:
            raise ConnectionLostError(self._lost)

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
            reason = self._closed_text(self._ws.close_code, self._ws.close_reason)
        except ConnectionClosed as exc:
            reason = self._why(exc)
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
        await asyncio.shield(self._ws.close())
