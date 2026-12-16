"""Mail a session's outbox holds, given back to the relay it came from."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from biff.daemon.domain.relay_errors import RELAY_ERRORS
from biff.daemon.operations.inbox import Inbox

if TYPE_CHECKING:
    from biff.daemon.operations.sessions import Session
    from biff.wire.models import Message

__all__ = ["refile_held_mail"]

logger = logging.getLogger(__name__)


async def refile_held_mail(session: Session) -> None:
    """Give the relay back every message the session's outbox holds.

    A consuming relay gave that mail up at fetch.  While it is held here it is
    out of reach of the drain that ends or expires the session, and of a
    restarted daemon.

    Every message is attempted: one the relay refuses stays held and is
    logged, and the first such failure is raised once the rest were tried.
    """
    inbox = Inbox(session.context, (), ())
    outcomes = [
        await _attempt(session, inbox, message) for message in session.outbox.held()
    ]
    if failures := [outcome for outcome in outcomes if outcome is not None]:
        raise failures[0]


async def _attempt(
    session: Session, inbox: Inbox, message: Message
) -> Exception | None:
    """File *message* again and release it; return the relay's refusal, if any."""
    try:
        if await inbox.refile(message):
            session.outbox.forget([message])
    except RELAY_ERRORS as exc:
        logger.warning("could not file held message %s again", message.id)
        return exc
    return None
