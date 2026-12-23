"""Answers one connection's requests: runs them, sends the reply, holds the acks."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Final, Self, final

from biff.daemon.domain.refusal import RefusalError
from biff.daemon.domain.relay_errors import RELAY_ERRORS
from biff.daemon.operations.acks import Acknowledgements
from biff.wire.frame_base import MAX_FRAME_BYTES
from biff.wire.frame_reply import ErrorCode, Reply, ReplyError
from biff.wire.frames import Frames
from biff.wire.log_hint import LOG_HINT

if TYPE_CHECKING:
    from biff.daemon.operations.attachment import Attachment
    from biff.daemon.operations.core import DaemonCore
    from biff.daemon.operations.read_method import Acknowledge
    from biff.wire.frame_ack import Ack
    from biff.wire.frame_client import Request

__all__ = ["REPLACED_REASON", "RequestAnswerer"]

logger = logging.getLogger(__name__)

REPLACED_REASON: Final = "session replaced by a newer run; reconnect"
_QUERIES = frozenset(
    {"read", "who", "finger", "last", "arrivals", "status", "session_ls"}
)


@final
class RequestAnswerer:
    """Serves the requests of one connection bound to one session.

    A reply carries its request's id, so replies may leave in any order.  What a
    reply carries that must not outlive a lost reply, such as mail marked read,
    runs only on the client's ack of that reply.
    """

    __slots__ = ("_acks", "_attachment", "_core", "_ending", "_last_query")
    _last_query: int
    _ending: set[asyncio.Task[Reply]]

    _attachment: Attachment
    _core: DaemonCore
    _acks: Acknowledgements

    def __new__(cls, attachment: Attachment, core: DaemonCore) -> Self:
        """Answer only the requests of the authenticated attachment."""
        self = super().__new__(cls)
        self._attachment = attachment
        self._core = core
        self._acks = Acknowledgements()
        self._last_query = 0
        self._ending = set()
        return self

    @staticmethod
    def is_query(request: Request) -> bool:
        """Identify operations that do not require an HTTP idempotency key."""
        return request.method in _QUERIES

    def submit(self, request: Request) -> asyncio.Task[Reply]:
        """Tie an end waiting for other operations to the lifetime of the caller."""
        session = self._attachment.session.session_id
        task = asyncio.create_task(
            self.prepare(request), name=f"biffd {session}: {request.method}"
        )
        if request.method == "end":
            self._ending.add(task)
            task.add_done_callback(self._ending.discard)
        return task

    def detach(self) -> None:
        """Cancel a waiting end. An end already forwarding mail owns its task."""
        for task in self._ending:
            task.cancel()

        if self._acks:
            logger.info(
                "session %s detached with %d unconfirmed replies; mail stays unread",
                self._attachment.session.session_id,
                len(self._acks),
            )

    async def prepare(self, request: Request, *, query_only: bool = False) -> Reply:
        """Build a bounded reply and hold its receipt until the client confirms."""
        if query_only:
            # The old client counts up from one. Never let a delayed receipt
            # confirm a different batch, even after the first receipt expired.
            if request.id <= self._last_query:
                return self.failure(
                    request.id, ErrorCode.INVALID_PARAMS, "query IDs must increase"
                )
            self._last_query = request.id
            if not self.is_query(request):
                return self.failure(
                    request.id,
                    ErrorCode.UNKNOWN_METHOD,
                    "Restart the session to use the current client for this command.",
                )
        reply, acknowledge = await self._answer(request)
        if (size := len(Frames.encode(reply).encode())) > MAX_FRAME_BYTES:
            msg = (
                f"{request.method} reply of {size} bytes exceeds the "
                f"{MAX_FRAME_BYTES}-byte frame limit; nothing was marked read"
            )
            logger.error("%s", msg)
            reply, acknowledge = (
                self.failure(request.id, ErrorCode.INTERNAL, msg),
                None,
            )
        if acknowledge is not None:
            # Before the send: the ack races it.
            self._acks.expect(request.id, acknowledge)
        return reply

    async def confirm(self, ack: Ack) -> bool:
        """Report whether the client's receipt completed the held operation."""
        if not self._attachment.is_current:
            return False
        try:
            async with asyncio.timeout(self._core.request_timeout):
                await self._acks.confirm(ack.id)
        except Exception:
            logger.exception("acknowledging request %d failed", ack.id)
            return False
        return True

    async def _answer(self, request: Request) -> tuple[Reply, Acknowledge | None]:
        """Run one request; no failure escapes this method.

        Returns the reply and the acknowledgement to run once it was sent.
        """
        method, core, attachment = request.method, self._core, self._attachment
        if not attachment.is_current:
            replaced = self.failure(
                request.id, ErrorCode.SESSION_REPLACED, REPLACED_REASON
            )
            self.log_refusal(attachment, method, replaced)
            return replaced, None
        try:
            async with asyncio.timeout(core.request_timeout):
                outcome = await core.methods.call(
                    attachment.session, method, request.params
                )
        except RefusalError as exc:
            refused = Reply(id=request.id, error=exc.reply_error)
            self.log_refusal(attachment, method, refused)
            return refused, None
        except TimeoutError:
            msg = f"{method} timed out after {core.request_timeout:g}s"
            logger.warning("session %s: %s", attachment.session.session_id, msg)
            return self.failure(request.id, ErrorCode.INTERNAL, msg), None
        except RELAY_ERRORS as exc:
            logger.warning("%s failed", method, exc_info=True)
            msg = f"{method} failed: {exc}"
            return self.failure(request.id, ErrorCode.INTERNAL, msg), None
        except Exception as exc:
            logger.exception("%s failed in biffd", method)
            msg = f"{method} failed in biffd: {exc}; {LOG_HINT}"
            return self.failure(request.id, ErrorCode.INTERNAL, msg), None
        reply = Reply(
            id=request.id,
            result=outcome.result,
            needs_ack=outcome.acknowledge is not None,
        )
        return reply, outcome.acknowledge

    @staticmethod
    def log_refusal(attachment: Attachment, method: str, reply: Reply) -> None:
        """Log a refusal biffd replied with, whole: the client's log gives its code.

        biffd's log belongs to the user who runs it, so it may carry what the
        client's must not, such as the user a session already belongs to.
        """
        error = reply.error
        if error is not None:
            logger.warning(
                "refused %s for session %s: %s: %s",
                method,
                attachment.session.session_id,
                error.code.value,
                error.message,
            )

    @staticmethod
    def failure(request_id: int, code: ErrorCode, message: str) -> Reply:
        """Return the reply that tells *request_id*'s client it failed with *code*."""
        return Reply(id=request_id, error=ReplyError(code=code, message=message))
