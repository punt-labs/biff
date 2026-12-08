"""Onset/recovery latch for talk-notification health logging."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Self, final


@final
@dataclass(frozen=True, slots=True)
class LatchMessages:
    """The three phase lines an onset/recovery latch logs.

    ``onset`` is the single WARNING logged when a failure first appears,
    ``retry`` the DEBUG logged per attempt while it persists, and
    ``recovery`` the single INFO logged on the first success afterward.
    """

    onset: str
    retry: str
    recovery: str


_RESUBSCRIBE = LatchMessages(
    onset="Talk notifications are down — re-subscribe failing, retrying each tick",
    retry="Talk re-subscribe still failing, will retry",
    recovery="Talk notifications recovered — re-subscribed",
)


@final
class TalkNotifyLatch:
    """Latch the once-per-episode logging of a failing talk operation.

    Re-establishing the always-on talk SUB (poller and REPL idle ticks) retries
    every ~2s against a wedged relay, so log one WARNING rather than flooding
    stderr.

    The resolution mirrors ``_ConnectionHealth``'s onset/recovery discipline:
    every failure logs at DEBUG (self-healing, per-attempt), the transition into
    the failing state logs one WARNING, and the first success after any failure
    logs one INFO recovery.  The latch clears on recovery so a later outage
    re-arms it.

    The wording is supplied via :class:`LatchMessages`.
    """

    _logger: logging.Logger
    _messages: LatchMessages
    _failing: bool

    def __new__(cls, logger: logging.Logger, messages: LatchMessages) -> Self:
        """Create a healthy latch with the supplied logging messages."""
        self = super().__new__(cls)
        self._logger = logger
        self._messages = messages
        self._failing = False
        return self

    @classmethod
    def for_resubscribe(cls, logger: logging.Logger) -> Self:
        """Return a latch worded for the always-on talk SUB re-subscribe path."""
        return cls(logger, _RESUBSCRIBE)

    def record_failure(self) -> None:
        """Log a failure — WARNING on onset, DEBUG thereafter."""
        if self._failing:
            self._logger.debug(self._messages.retry)
            return
        self._failing = True
        self._logger.warning(self._messages.onset)

    def record_success(self) -> None:
        """Log one INFO recovery on the first success after any failure."""
        if not self._failing:
            return
        self._failing = False
        self._logger.info(self._messages.recovery)
