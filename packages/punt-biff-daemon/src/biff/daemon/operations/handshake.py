"""The daemon's side of the handshake: prove the token, read the hello, attach."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Final, Self, final

from websockets.exceptions import ConnectionClosed

from biff.daemon.domain.refusal import HandshakeRefusedError, RefusalError
from biff.daemon.domain.relay_errors import RELAY_ERRORS
from biff.daemon.operations.resolver import ResolveError
from biff.wire.frame_base import PROTOCOL_VERSION
from biff.wire.frame_client import Hello
from biff.wire.frame_proof import Challenge, Handshake, Proof
from biff.wire.frame_reply import ErrorCode, Reply
from biff.wire.frames import FrameError, Frames
from biff.wire.log_hint import LOG_HINT
from biff.wire.relay_seed import RelayConflictError, RelaySeed

if TYPE_CHECKING:
    from pydantic import JsonValue

    from biff.daemon.operations.attachment import Attachment
    from biff.daemon.operations.core import DaemonCore
    from biff.daemon.operations.wire import Wire

__all__ = ["ServerHandshake"]

logger = logging.getLogger(__name__)

_HELLO_TIMEOUT_SECONDS: Final = 5.0
_HELLO_ID: Final = 0


@final
class ServerHandshake:
    """Admits the clients that hold the token, and binds each to a session.

    A connection earns no state until it passes the handshake: a challenge, the
    daemon's proof of the token, and a hello whose MAC binds both nonces.
    """

    __slots__ = ("_core", "_token")

    _token: str
    _core: DaemonCore

    def __new__(cls, token: str, core: DaemonCore) -> Self:
        """Create a handshake that admits clients holding *token*."""
        self = super().__new__(cls)
        self._token = token
        self._core = core
        return self

    async def authenticate(
        self, wire: Wire, *, binding: str = ""
    ) -> tuple[Attachment, Hello]:
        """Return the attachment and this connection's verified hello together.

        The daemon nonce is made here and lives only in this call, so a MAC is
        good for one connection and one attempt.

        Raises:
            HandshakeRefusedError: The client sent something other than a
                challenge and then a hello, sent a MAC that does not bind this
                connection's nonces, spoke another protocol version, or was
                refused by the session table.
        """
        challenge = await self._read(wire, Challenge, "expected a challenge")
        daemon_nonce = Handshake.fresh_nonce()
        mac = Handshake.daemon_mac(self._token, challenge.client_nonce, daemon_nonce)
        if not await wire.send(Proof(daemon_nonce=daemon_nonce, mac=mac)):
            msg = "client left before the proof was sent"
            raise HandshakeRefusedError(msg)
        hello = await self._read(wire, Hello, "expected a hello")
        expected = Handshake.client_mac(
            self._token, daemon_nonce, challenge.client_nonce
        )
        if not Handshake.matches(hello.mac, expected):
            msg = "hello MAC did not match this connection's nonces"
            raise HandshakeRefusedError(msg)
        try:
            attachment = await self._attach(hello)
            attachment.restrict_methods(hello)
        except RefusalError as exc:
            await wire.send(Reply(id=_HELLO_ID, error=exc.reply_error))
            raise HandshakeRefusedError(str(exc)) from exc
        result: dict[str, JsonValue] = {
            "protocol": PROTOCOL_VERSION,
            "session_key": attachment.session.context.session_key,
            "relay_seed": self._core.relay_seed.describe(),
        }
        if binding:
            result["binding"] = binding
        try:
            if not await wire.send(Reply(id=_HELLO_ID, result=result)):
                raise HandshakeRefusedError("client left before the hello reply")
        except BaseException:
            self._core.sessions.release(attachment)
            raise
        return attachment, hello

    @staticmethod
    async def _read[F: Challenge | Hello](wire: Wire, kind: type[F], why: str) -> F:
        """Read one *kind* frame, checking its protocol version first.

        The version is read from the raw object before the frame is validated, so
        a client of another version, whose frames may have another shape, is told
        which versions are involved instead of being closed without a word.

        Raises:
            HandshakeRefusedError: The frame is late, malformed, not a *kind*,
                or of another protocol version.
        """
        try:
            raw = await asyncio.wait_for(wire.receive(), timeout=_HELLO_TIMEOUT_SECONDS)
        except TimeoutError as exc:
            msg = f"{why}: nothing arrived within {_HELLO_TIMEOUT_SECONDS:g}s"
            raise HandshakeRefusedError(msg) from exc
        except ConnectionClosed as exc:
            msg = f"client left while biffd waited for it ({why})"
            raise HandshakeRefusedError(msg) from exc
        try:
            text = raw if isinstance(raw, str) else raw.decode()
        except UnicodeDecodeError as exc:
            raise HandshakeRefusedError(why) from exc
        version = Frames.version_of(text)
        if version is not None and version != PROTOCOL_VERSION:
            refusal = ServerHandshake._version_refusal(version)
            await wire.send(Reply(id=_HELLO_ID, error=refusal.reply_error))
            raise HandshakeRefusedError(f"client speaks protocol {version}")
        try:
            frame = Frames.decode(text)
        except FrameError as exc:
            raise HandshakeRefusedError(why) from exc
        if not isinstance(frame, kind):
            raise HandshakeRefusedError(why)
        return frame

    @staticmethod
    def _version_refusal(version: int) -> RefusalError:
        msg = (
            f"client speaks protocol {version}, biffd speaks {PROTOCOL_VERSION}; "
            "stop the running `biff daemon serve` and start it again, or upgrade "
            "the client"
        )
        return RefusalError.of(ErrorCode.UNSUPPORTED_VERSION, msg)

    async def _attach(self, hello: Hello) -> Attachment:
        """Resolve the hello's session and attach to it.

        Raises:
            RefusalError: The directory has no biff configuration, the relay is
                unreachable or too slow, the session id belongs to another user,
                or biffd failed in a way its log explains.
        """
        core = self._core
        try:
            async with asyncio.timeout(core.attach_timeout):
                # An end resolves no relay and sends no credential, so it is not
                # compared: a hook that runs in another environment than the client
                # that opened the session must still be able to end it.
                if hello.ends:
                    return await core.sessions.attach_ending(hello)
                core.relay_seed.admit(RelaySeed.from_wire(hello.relay))
                resolved = await core.resolver.resolve(hello)
                return await core.sessions.open(hello, resolved, core.pool)
        except RefusalError:
            raise
        except (ResolveError, RelayConflictError) as exc:
            raise RefusalError.of(ErrorCode.BAD_HELLO, str(exc)) from exc
        except TimeoutError as exc:
            msg = f"relay did not answer within {core.attach_timeout:g}s"
            raise RefusalError.of(ErrorCode.INTERNAL, msg) from exc
        except RELAY_ERRORS as exc:
            raise RefusalError.of(ErrorCode.INTERNAL, self._unreachable(exc)) from exc
        except Exception as exc:
            if isinstance(exc, MemoryError):
                raise  # not a failure of this hello to describe
            # The kind and the place, never the text: it may quote a setting.
            logger.error(
                "hello for session %s failed: %s",
                hello.session_id,
                RefusalError.place_of(exc),
            )
            msg = f"hello failed in biffd ({type(exc).__name__}); {LOG_HINT}"
            raise RefusalError.of(ErrorCode.INTERNAL, msg) from None

    @staticmethod
    def _unreachable(exc: BaseException) -> str:
        """Say why the relay cannot be reached, with the way out when it is a path."""
        msg = f"cannot reach the relay: {exc}"
        if isinstance(exc, OSError) and exc.filename is not None:
            # A path the relay could not use, not a dropped connection.
            msg += "; check its permissions, or choose another relay in config"
        return msg
