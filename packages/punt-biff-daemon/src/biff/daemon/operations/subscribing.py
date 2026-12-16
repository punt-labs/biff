"""Starts the arrival subscription of one connection."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from biff.daemon.domain.refusal import ClientGoneError
from biff.daemon.domain.tasks import spawn_supervised
from biff.daemon.operations.request_answerer import REPLACED_REASON, RequestAnswerer
from biff.daemon.operations.subscription import Subscription
from biff.daemon.operations.wire import INTERNAL_ERROR, Wire
from biff.wire.frame_reply import ErrorCode, Reply
from biff.wire.log_hint import LOG_HINT

if TYPE_CHECKING:
    from biff.daemon.operations.attachment import Attachment
    from biff.daemon.operations.core import DaemonCore
    from biff.wire.frame_client import Subscribe
    from biff.wire.frames import Event

__all__ = ["ArrivalSubscriber"]


@final
class ArrivalSubscriber:
    """Starts the one arrival subscription a connection may hold."""

    __slots__ = ("_attachment", "_core", "_wire")

    _wire: Wire
    _attachment: Attachment
    _core: DaemonCore

    def __new__(cls, wire: Wire, attachment: Attachment, core: DaemonCore) -> Self:
        """Subscribe *attachment*'s session, sending events over *wire*."""
        self = super().__new__(cls)
        self._wire = wire
        self._attachment = attachment
        self._core = core
        return self

    def start(self, request: Subscribe) -> Reply:
        """Start the arrival subscription, or say why not."""
        attachment, wire, core = self._attachment, self._wire, self._core
        if not attachment.is_current:
            replaced = RequestAnswerer.failure(
                request.id, ErrorCode.SESSION_REPLACED, REPLACED_REASON
            )
            RequestAnswerer.log_refusal(attachment, "subscribe", replaced)
            return replaced

        async def send(event: Event) -> None:
            if not await wire.send(event):
                raise ClientGoneError

        def died(_exc: BaseException) -> None:
            reason = f"subscription failed in biffd; {LOG_HINT}"
            spawn_supervised(wire.close(INTERNAL_ERROR, reason), "close")

        subscription = Subscription(
            attachment.session, send, core.seq, core.poll_interval
        )
        task = spawn_supervised(subscription.run(), "subscription", died)
        if not attachment.hold_subscription(task):
            task.cancel()
            msg = "this connection is already subscribed"
            already = RequestAnswerer.failure(
                request.id, ErrorCode.ALREADY_SUBSCRIBED, msg
            )
            RequestAnswerer.log_refusal(attachment, "subscribe", already)
            return already
        return Reply(id=request.id, result={"subscribed": True})
