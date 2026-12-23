"""One connection's hold on a session."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from biff.daemon.operations.connection_hold import ConnectionHold

if TYPE_CHECKING:
    import asyncio
    from collections.abc import Callable

    from biff.daemon.operations.sessions import Session
    from biff.wire.frame_client import Hello

__all__ = ["Attachment"]


@final
class Attachment:
    """A connection bound to one session for the length of the connection."""

    __slots__ = ("_hold", "_run", "_session")

    _session: Session
    _run: str
    _hold: ConnectionHold

    def __new__(cls, session: Session, run: str) -> Self:
        """Attach to *session* as the run *run* ("" when the client claims none)."""
        self = super().__new__(cls)
        self._session = session
        self._run = run
        self._hold = ConnectionHold()
        return self

    def restrict_methods(self, hello: Hello) -> None:
        """Prevent a signed lifecycle request from becoming a mailbox client."""
        self._hold.restrict_methods(hello)

    def require_method(self, method: str) -> None:
        """Check the authenticated operation before dispatch or subscription."""
        self._hold.require_method(method)

    @property
    def session(self) -> Session:
        """The session this connection is bound to, and no other."""
        return self._session

    @property
    def is_current(self) -> bool:
        """Whether this connection's run is still the session's run.

        A session with no current run (no client has claimed one) has no newer
        run to be replaced by, so a connection that ends it still counts.
        """
        return not self._session.run or self._run in ("", self._session.run)

    def on_replaced(self, callback: Callable[[], None]) -> None:
        """Call *callback* when a newer run replaces this connection's run."""
        self._hold.on_replaced(callback)

    def on_ended(self, callback: Callable[[], None]) -> None:
        """Call *callback* when the session this connection is bound to ends."""
        self._hold.on_ended(callback)

    def replaced_by(self, run: str) -> bool:
        """Whether a hello for *run* replaces the run this connection claims."""
        return self._run not in ("", run)

    def replace(self) -> None:
        """Release the subscription and tell the owner this run is over."""
        self._hold.replace()

    def end(self) -> None:
        """Release the subscription and tell the owner the session is over."""
        self._hold.end()

    def hold_subscription(self, task: asyncio.Task[None]) -> bool:
        """Keep *task* as this connection's subscription; refuse a second one."""
        return self._hold.hold_subscription(task)

    def release_subscription(self) -> None:
        """Stop this connection's subscription, if it has one."""
        self._hold.release_subscription()

    def detach(self) -> None:
        """Release the connection's hold; the session stays, dormant if alone."""
        self.release_subscription()
        self._session.detach(self)
