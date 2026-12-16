"""Counting a request as the activity of the session that made it."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from biff.daemon.domain.relay_errors import RELAY_ERRORS

if TYPE_CHECKING:
    from biff.daemon.operations.sessions import Session

__all__ = ["count_activity"]

logger = logging.getLogger(__name__)


async def count_activity(session: Session) -> None:
    """Move *session*'s activity clock, which routes mail and shows as idle time.

    A relay that cannot stamp the clock is not fatal: the stamp must not stop the
    request it describes, because ``talk_end`` has to hang up and a command has its
    own relay errors to report.
    """
    try:
        await session.touch()
    except RELAY_ERRORS as exc:
        logger.warning("could not count a request as activity: %s", exc)
