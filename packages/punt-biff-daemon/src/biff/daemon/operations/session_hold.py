"""What holds a session while it works: mail moves, requests run, an end waits."""

from __future__ import annotations

import asyncio
import secrets
import time
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Self, final

from biff.daemon.domain.refusal import RefusalError
from biff.wire.frame_reply import ErrorCode

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from biff.wire.frame_client import Hello

__all__ = ["SessionHold"]

REGISTRATION_SECONDS = 24 * 3600


@final
class SessionHold:
    """The two holds on one session.

    ``exclusive`` serializes mail moving in or out of its outbox.  ``requests``
    counts the requests running, so an end can wait for those it found and refuse
    new ones: an end deletes the session's row, and a request that was running
    would write it back.
    """

    __slots__ = ("_busy", "_count", "_ending", "_idle", "_queued")

    _busy: asyncio.Lock
    _queued: int
    _count: int
    _idle: asyncio.Event
    _ending: bool

    def __new__(cls) -> Self:
        """Start with nothing held and no end begun."""
        self = super().__new__(cls)
        self._busy = asyncio.Lock()
        self._queued = 0
        self._count = 0
        self._idle = asyncio.Event()
        self._idle.set()
        self._ending = False
        return self

    @property
    def queued(self) -> int:
        """How many callers hold :meth:`exclusive` or wait for it.

        Nothing in the daemon reads it: a test waits for it to reach a number to
        know a caller is parked at the hold, instead of guessing how long that takes.
        """
        return self._queued

    @asynccontextmanager
    async def exclusive(self) -> AsyncGenerator[None]:
        """Hold the session while mail moves in or out of its outbox.

        A read holds it from the fetch to the merge into the outbox, and ending
        or expiring the session holds it while it forwards the outbox and drains
        the relay, so neither can run between the other's steps.
        """
        self._queued += 1
        try:
            async with self._busy:
                yield
        finally:
            self._queued -= 1

    @asynccontextmanager
    async def requests(self, *, counted: bool, refuse: bool) -> AsyncGenerator[None]:
        """Hold the session for one request; *refuse* it when the session is over.

        Raises:
            RefusalError: *refuse*, or an end has begun.
        """
        if not counted:
            yield
            return
        if refuse or self._ending:
            msg = "session ended; start a new session"
            raise RefusalError.of(ErrorCode.SESSION_ENDED, msg)
        self._count += 1
        self._idle.clear()
        try:
            yield
        finally:
            self._count -= 1
            if self._count == 0:
                self._idle.set()

    async def begin_end(self) -> None:
        """Refuse new requests, and wait for those running to finish."""
        self._ending = True
        await self._idle.wait()

    def abort_end(self) -> None:
        """Accept requests again: the end failed, and the session goes on."""
        self._ending = False


@final
class ProxyRegistration:
    """A reconnect reference, scoped to a single live run."""

    __slots__ = ("_issued", "_reference", "_run")

    _issued: float
    _reference: str
    _run: str

    def __new__(cls) -> Self:
        """Start with no proxy registration."""
        self = super().__new__(cls)
        self._issued = 0.0
        self._reference = self._run = ""
        return self

    def register(self, run: str) -> str:
        """Name this live run for MCP reconnects without exposing the account."""
        if not run:
            raise ValueError("no active run")
        self._run = run
        self._issued = time.monotonic()
        self._reference = "biff.v1." + secrets.token_hex(24)
        return self._reference

    def invalidate(self) -> None:
        """Keep requiring a reference, but never reuse a retired run's value."""
        self._run = ""

    def admits(self, reference: str, hello: Hello, cwd: str, run: str) -> bool:
        """Permit a bare ID only if this session never issued a reference."""
        if not reference:
            return not self._reference
        return (
            hello.cwd == cwd
            and hello.main_agent_id == run
            and self.matches(reference, run)
        )

    def matches(self, registration: str, run: str) -> bool:
        """Accept only a reference issued during this session and run."""
        return (
            bool(run)
            and self._run == run
            and self._reference == registration
            and time.monotonic() - self._issued < REGISTRATION_SECONDS
        )


@final
class SessionLife:
    """When a session ended, and how long it has had no connection."""

    __slots__ = ("_idle_since", "_proxy")

    _idle_since: float
    _proxy: ProxyRegistration | None

    def __new__(cls) -> Self:
        """Start not ended, with the idle clock at now."""
        self = super().__new__(cls)
        self._proxy = ProxyRegistration()
        self._idle_since = time.monotonic()
        return self

    @property
    def proxy(self) -> ProxyRegistration:
        """Return reconnect state only while the session exists."""
        if self._proxy is None:
            msg = "session ended; start a new session"
            raise RefusalError.of(ErrorCode.SESSION_ENDED, msg)
        return self._proxy

    @property
    def is_ended(self) -> bool:
        """Whether the session was ended; it answers no more reads."""
        return self._proxy is None

    def mark_ended(self) -> None:
        """Record that the session was ended."""
        self._proxy = None

    def mark_idle(self) -> None:
        """Start counting the session's dormancy from now."""
        if self._proxy is not None:
            self._idle_since = time.monotonic()

    def rest_for(self, seconds: float) -> None:
        """Count the session as dormant for *seconds* already: a restored one is."""
        self._idle_since = time.monotonic() - seconds

    def idle_for(self) -> float:
        """Return the seconds since the last connection left, or since the start."""
        return time.monotonic() - self._idle_since
