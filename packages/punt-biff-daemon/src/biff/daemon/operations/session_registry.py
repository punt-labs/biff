"""Session registration: the resumable TTY alias."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, final

from biff.wire.tty import claim_tty_name, validate_reclaimable_name

if TYPE_CHECKING:
    from biff.daemon.domain.relay_port import Relay

__all__ = ["ResumableName"]

logger = logging.getLogger(__name__)


@final
class ResumableName:
    """The TTY alias a session claims, preferring the one it last held.

    A resumed session keeps its ``ttyN``: the relay remembers it as a hint under
    the routing token (``tty_hex``, the session id under identity routing).
    """

    __slots__ = ("_relay", "_session_key", "_tty_hex", "_user")

    _relay: Relay
    _user: str
    _tty_hex: str
    _session_key: str

    def __new__(cls, relay: Relay, user: str, tty_hex: str, session_key: str) -> Self:
        """Name the alias of *session_key*, held by *user* on *relay*."""
        self = super().__new__(cls)
        self._relay = relay
        self._user = user
        self._tty_hex = tty_hex
        self._session_key = session_key
        return self

    async def claim(self, preferred: str | None = None) -> str:
        """Claim an alias, preferring *preferred*, else the one last held.

        Raises:
            ValueError: *preferred* was requested explicitly and is taken.
        """
        from_hint = preferred is None
        name = await self._hint() if preferred is None else preferred
        if name is None:
            from_hint = False
        try:
            tty_name = await claim_tty_name(
                self._relay, self._user, self._session_key, preferred=name
            )
        except ValueError:
            # Only a name that came from the resume hint falls back: the prior
            # ttyN was taken while this session was gone, so reassign the
            # lowest-free alias.  Routing is unaffected (the inbox keys on the
            # session_id); only the human-facing alias moves.  An explicitly
            # requested name still raises to its caller.
            if not from_hint:
                raise
            tty_name = await claim_tty_name(
                self._relay, self._user, self._session_key, preferred=None
            )
            logger.info("prior alias %s taken on resume; reassigned %s", name, tty_name)
        else:
            if from_hint:
                logger.info("reclaimed prior alias %s on resume", tty_name)
        return tty_name

    async def _hint(self) -> str | None:
        """Return the alias this session last held, or ``None`` when unusable.

        The hint is team-writable and flows into a KV key and NATS subject via
        ``claim_tty_name``, so it is validated here, at the trust boundary.  A
        malformed or namespace-colliding value is ignored, never claimed.
        """
        candidate = await self._relay.get_session_tty_hint(self._user, self._tty_hex)
        if candidate is None:
            return None
        if validate_reclaimable_name(candidate) is not None:
            logger.warning("ignoring malformed reclaim hint; using a fresh alias")
            return None
        return candidate
