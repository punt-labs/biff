"""Shared message-delivery orchestration for the MCP tool and CLI command.

Both surfaces send through :meth:`Courier.deliver` so a fix to delivery
semantics (retry policy, failure reporting) applies to both without one
drifting from the other.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, final

from nats.errors import Error as NatsError

from biff.wire.models import Message

if TYPE_CHECKING:
    from biff.daemon.domain.relay_port import Relay

_log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Delivery:
    """Outcome of a delivery: the sender-facing text and whether it succeeded."""

    text: str
    ok: bool
    parts: int


@final
class Courier:
    """Delivers one sender's messages over a relay."""

    __slots__ = ("_from_tty", "_from_user", "_relay", "_session_key")

    _relay: Relay
    _from_user: str
    _from_tty: str
    _session_key: str

    def __new__(
        cls, relay: Relay, *, from_user: str, from_tty: str, session_key: str
    ) -> Self:
        """Send as *from_user* on *from_tty*, authorised by *session_key*."""
        self = super().__new__(cls)
        self._relay = relay
        self._from_user = from_user
        self._from_tty = from_tty
        self._session_key = session_key
        return self

    async def deliver(
        self,
        *,
        to_user: str,
        target_repo: str | None,
        chunks: list[str],
        display: str,
    ) -> Delivery:
        """Deliver chunks, retrying once from the first undelivered chunk on failure.

        Returns a :class:`Delivery` carrying the user-facing text and a success
        flag. Delivery is awaited here, not fire-and-forget: a fire-and-forget
        design that returns "Message sent"
        before delivery is even attempted leaves a publish failure — surfaced
        only as a background log line nobody reads — reporting a message as
        arrived when it never did, with no error on either end and no recovery
        path. On a transport failure, retry once from the first
        undelivered chunk rather than restarting from the first chunk —
        mirroring the recovery pattern observed for read_messages (every
        session-reported occurrence cleared on the very next attempt).

        Each chunk's ``Message`` (and therefore its ``id``) is built once, up
        front, and the SAME instance is reused if a retry is needed —
        ``NatsRelay.deliver`` publishes with ``Nats-Msg-Id`` set to that id, so
        JetStream's own deduplication catches the case where the original
        publish actually landed on the server and only its ack was lost to
        the timeout. Constructing a fresh ``Message`` per retry attempt would
        give the retry a different id, defeating that dedup entirely.
        """
        messages = [
            Message(
                from_user=self._from_user,
                from_tty=self._from_tty,
                to_user=to_user,
                body=chunk,
            )
            for chunk in chunks
        ]

        async def _deliver_one(msg: Message) -> None:
            await self._relay.deliver(
                msg, sender_key=self._session_key, target_repo=target_repo
            )

        delivered = 0
        try:
            for msg in messages:
                await _deliver_one(msg)
                delivered += 1
        except (TimeoutError, NatsError, OSError):
            # Only retry transport-shaped failures. A ValueError from
            # deliver()'s own validation (from_user/to_user/repo) is
            # deterministic — retrying it wastes a round trip and always
            # fails identically, so it is not caught here and propagates as
            # a real error instead of being reported as "failed twice".
            # The log keeps this first failure even when the retry succeeds.
            _log.info(
                "Message delivery failed at part %d/%d; retrying",
                delivered + 1,
                len(chunks),
                exc_info=True,
            )
            try:
                for msg in messages[delivered:]:
                    await _deliver_one(msg)
                    delivered += 1
            except (TimeoutError, NatsError, OSError):
                # Never interpolate str(exc) into the returned text: this
                # string reaches the model / chat transcript verbatim
                # (/biff:write echoes it), and NatsRelay's own docstrings
                # already flag that exception text from this layer can embed
                # transport URLs or raw frame content.  The log is not the
                # transcript, so it keeps the cause (errno, strerror, traceback).
                _log.warning(
                    "Message delivery failed twice (delivered %d/%d parts)",
                    delivered,
                    len(chunks),
                    exc_info=True,
                )
                return Delivery(
                    text=(
                        f"Could not deliver to {display} — failed twice. "
                        f"{delivered}/{len(chunks)} part(s) confirmed sent; "
                        "the rest may not have arrived. Not confirmed sent."
                    ),
                    ok=False,
                    parts=len(chunks),
                )
            except Exception as exc:
                # Not a transport failure, so a bug: let it surface, but keep
                # the sender's count of what did arrive (a count, never the
                # exception's own text).
                exc.add_note(f"{delivered}/{len(chunks)} part(s) confirmed sent.")
                raise
        return Courier._sent(display, len(chunks))

    @staticmethod
    def _sent(display: str, parts: int) -> Delivery:
        """Return the success result for *parts* chunks delivered to *display*."""
        suffix = f" ({parts} parts)" if parts > 1 else ""
        return Delivery(
            text=f"Message sent to {display}.{suffix}", ok=True, parts=parts
        )
