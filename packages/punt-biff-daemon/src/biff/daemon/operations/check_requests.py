"""A doctor's channel-check requests, turned into tokens for the session."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, final

from biff.daemon.domain.channel_check_messages import CheckRequest
from biff.daemon.domain.channel_check_port import CheckRefusedError
from biff.daemon.domain.relay_errors import RELAY_ERRORS
from biff.daemon.operations.check_hop import CheckHop, ForeignReplyError

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from biff.daemon.operations.talk_feed import TalkMessage

__all__ = ["CheckRequests"]

logger = logging.getLogger(__name__)


@final
class CheckRequests:
    """Hands each well-formed request to the check hop and tells a doctor why not."""

    __slots__ = ("_hop", "_refuse", "_session_key")

    _session_key: str
    _hop: CheckHop
    # None when the relay cannot carry a refusal: the doctor then waits out its check.
    _refuse: Callable[[str, str], Awaitable[None]] | None

    def __new__(
        cls,
        session_key: str,
        refuse: Callable[[str, str], Awaitable[None]] | None,
    ) -> Self:
        """Create requests for *session_key*; *refuse* publishes a reason."""
        self = super().__new__(cls)
        self._session_key = session_key
        self._hop = CheckHop()
        self._refuse = refuse
        return self

    @property
    def hop(self) -> CheckHop:
        """The channel check this session's requests are made into."""
        return self._hop

    async def on_check(self, msg: TalkMessage) -> None:
        """Turn a doctor's request into a token, or drop what is not a request."""
        try:
            request = CheckRequest.from_payload(msg.data)
        except ValueError:
            logger.debug("channel check request dropped: malformed", exc_info=True)
            return
        try:
            self._hop.request(request.reply)
        except ForeignReplyError as exc:
            logger.warning("channel check refused for %s: %s", self._session_key, exc)
        except CheckRefusedError as exc:
            logger.warning("channel check refused for %s: %s", self._session_key, exc)
            await self._send_refusal(request.reply, str(exc))

    async def _send_refusal(self, reply: str, reason: str) -> None:
        """Tell the doctor why, so it does not wait out the check."""
        if self._refuse is None:
            return
        try:
            await self._refuse(reply, reason)
        except RELAY_ERRORS:
            logger.warning("channel check refusal not sent", exc_info=True)
