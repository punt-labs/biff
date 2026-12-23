"""The daemon's ``read`` method: the next batch of unread mail, acknowledged late."""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Self, final
from weakref import WeakValueDictionary

from biff.daemon.domain.read_batch import ReadBatcher
from biff.daemon.domain.refusal import RefusalError
from biff.daemon.domain.shared_reads import SharedReads
from biff.daemon.operations.activity_count import count_activity
from biff.daemon.operations.read_steps import ReadSteps
from biff.daemon.operations.uncancellable import Uncancellable
from biff.wire.frame_base import MAX_FRAME_BYTES
from biff.wire.frame_reply import ErrorCode

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from pydantic import JsonValue

    from biff.daemon.domain.params import Params
    from biff.daemon.operations.sessions import Session

__all__ = ["READ_BUDGET_BYTES", "Acknowledge", "Outcome", "ReadMethod"]

type Acknowledge = Callable[[], Awaitable[None]]

READ_BUDGET_BYTES = MAX_FRAME_BYTES // 2
"""The most one ``read`` reply carries, rows and rendered text together, in bytes.

Half the frame limit leaves the other half for the frame's own fields, so a
batch can never be refused by the client.
"""


@dataclass(frozen=True)
class Outcome:
    """A method's wire result, and what to do once that result has been delivered.

    ``acknowledge`` is for effects that must not happen if the reply is lost:
    marking mail read.  The connection runs it only after the reply was written.
    """

    result: JsonValue
    acknowledge: Acknowledge | None = None


@final
class ReadMethod:
    """Serves ``read``: the mail fitted to a byte budget, held until delivered."""

    __slots__ = ("_budget", "_shared")

    _budget: int
    _shared: WeakValueDictionary[tuple[int, str], SharedReads]

    def __new__(cls, budget: int | None = None) -> Self:
        """Serve batches of at most *budget* bytes of JSON; the rest stays unread.

        Without a *budget* a batch is capped at :data:`READ_BUDGET_BYTES`.
        """
        self = super().__new__(cls)
        self._budget = READ_BUDGET_BYTES if budget is None else budget
        self._shared = WeakValueDictionary()
        return self

    async def read(self, session: Session, p: Params) -> Outcome:
        """Return the next batch of unread mail, acknowledged once delivered.

        Fetched mail is held in the session's outbox until its reply is confirmed,
        because some relays consume mail at fetch: a lost reply is served again by
        the next ``read``.  What a truncated batch leaves behind goes back to such
        a relay, so everything that drains the session finds it.  The batch is as
        much as fits the read budget in bytes; a message larger than the budget
        alone is clipped, never sent whole.  ``more`` counts what the batch
        leaves: held mail and mail still on the relay behind a bounded fetch.

        The request timeout cancels the caller, not the read: a fetch that
        consumed mail runs on to where the mail is held.
        """
        p.done()
        ctx = session.context
        shared = SharedReads()
        if not ctx.relay.consumes_on_fetch:
            # RelayPool shares one relay object per target within this daemon.
            key = id(ctx.relay), ctx.user
            shared = self._shared.setdefault(key, shared)
        fetch = partial(self._read, self._budget, shared)
        return await Uncancellable.holding(session, fetch, "read")

    @staticmethod
    async def _read(budget: int, shared: SharedReads, session: Session) -> Outcome:
        async with shared.lock:
            if session.life.is_ended:
                msg = "session ended; start a new session"
                raise RefusalError.of(ErrorCode.SESSION_ENDED, msg)
            outcome = await ReadMethod._fetch(budget, shared, session)
        if outcome.acknowledge is not None:
            await count_activity(session)
        return outcome

    @staticmethod
    def _active(session: Session) -> Callable[[], bool]:
        run = session.run

        def active() -> bool:
            return (
                session.run == run
                and not session.life.is_ended
                and not session.is_dormant
            )

        return active

    @staticmethod
    async def _fetch(budget: int, shared: SharedReads, session: Session) -> Outcome:
        active = ReadMethod._active(session)
        inbox = await ReadSteps.unread(session)
        pending = shared.available(session, session.outbox.merge(inbox.messages))
        fitted = ReadBatcher(budget).fit(pending)
        batch = fitted.messages
        result: dict[str, JsonValue] = {
            "data": fitted.data,
            "error": False,
            "text": fitted.text,
        }
        # The backlog summary is a hint for ``more``; a relay that fails to report
        # it must not sink a batch that was already fetched and is deliverable.
        # Mail given back to the relay is counted by the relay's own backlog.
        left = len(pending) - len(batch)
        left -= await ReadSteps.refile(session, inbox, pending, batch)
        left += await ReadSteps.backlog(inbox)
        if left > 0:
            result["more"] = left
        if not batch:
            return Outcome(result)
        mark = partial(ReadSteps.delivered, session, inbox, batch)
        if session.context.relay.consumes_on_fetch:
            return Outcome(result, mark)

        return Outcome(result, shared.reserve(session, batch, mark, active))
