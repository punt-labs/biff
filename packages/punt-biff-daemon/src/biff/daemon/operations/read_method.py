"""The daemon's ``read`` method: the next batch of unread mail, acknowledged late."""

from __future__ import annotations

import json
from collections import deque
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Self, final
from uuid import uuid4
from weakref import WeakKeyDictionary, WeakValueDictionary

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
    from biff.daemon.operations.attachment import Attachment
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

    async def read(self, reader: Attachment, p: Params) -> Outcome:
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
        session = reader.session
        ctx = session.context
        shared = SharedReads()
        if not ctx.relay.consumes_on_fetch:
            # RelayPool shares one relay object per target within this daemon.
            key = id(ctx.relay), ctx.user
            shared = self._shared.setdefault(key, shared)
        fetch = partial(self._read, self._budget, reader, shared)
        return await Uncancellable.holding(session, fetch, "read")

    @staticmethod
    async def _read(
        budget: int, reader: Attachment, shared: SharedReads, session: Session
    ) -> Outcome:
        async with shared.lock:
            if session.life.is_ended:
                msg = "session ended; start a new session"
                raise RefusalError.of(ErrorCode.SESSION_ENDED, msg)
            outcome = await ReadMethod._fetch(budget, shared, reader)
        if outcome.acknowledge is not None:
            await count_activity(session)
        return outcome

    @staticmethod
    async def _fetch(budget: int, shared: SharedReads, reader: Attachment) -> Outcome:
        session = reader.session

        inbox = await ReadSteps.unread(session)
        pending = shared.available(reader, session.outbox.merge(inbox.messages))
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

        active = partial(session.holds_read, reader)
        return Outcome(result, shared.reserve(reader, batch, mark, active))

    @final
    class Talk:
        """Hold a consuming Talk reply until the same run confirms its display."""

        __slots__ = ("_fetch", "_pending")
        _pending: WeakKeyDictionary[Session, tuple[str, deque[dict[str, JsonValue]]]]
        _fetch: Callable[[Attachment, Params], Awaitable[dict[str, JsonValue]]]

        def __new__(
            cls, fetch: Callable[[Attachment, Params], Awaitable[dict[str, JsonValue]]]
        ) -> Self:
            """Keep at most one batch per session without prolonging its life."""
            self = super().__new__(cls)
            self._fetch = fetch
            self._pending = WeakKeyDictionary()
            return self

        async def read(self, reader: Attachment, params: Params) -> Outcome:
            """Shield an opt-in Talk drain from caller cancellation."""
            hold = params.flag("hold", default=False)
            params.done()
            if not hold:
                async with reader.session.hold.exclusive():
                    if self._current(reader.session):
                        raise RefusalError.of(
                            ErrorCode.SESSION_CONFLICT,
                            "An earlier Talk read awaits display in the terminal.",
                        )
                    if not reader.session.holds_read(reader):
                        raise RefusalError.of(
                            ErrorCode.SESSION_REPLACED, "Inactive Talk reader"
                        )
                    return Outcome(await self._fetch(reader, params))
            return await Uncancellable.holding(
                reader.session, partial(self._take, reader, params), "talk_read"
            )

        def _current(self, session: Session) -> deque[dict[str, JsonValue]] | None:
            prior = self._pending.get(session)
            if prior is None:
                return None
            if prior[0] == session.run:
                return prior[1]
            del self._pending[session]
            return None

        async def _take(
            self, reader: Attachment, params: Params, session: Session
        ) -> Outcome:
            _require_run(reader)
            held = self._current(session)
            if held:
                payload = held[0]
            else:
                payload = await self._capture(reader, params)
                _require_run(reader)
            batch = payload.get("batch_id")
            if not isinstance(batch, str):
                return Outcome(payload)
            return Outcome(payload, partial(self._confirm, reader, batch))

        async def _capture(
            self, reader: Attachment, params: Params
        ) -> dict[str, JsonValue]:
            session = reader.session
            run = session.run
            payload = await self._fetch(reader, params)
            data = payload["data"]
            if isinstance(data, dict) and any(
                data.get(k)
                for k in (
                    "messages",
                    "invites",
                    "reports",
                    "dropped",
                    "ended",
                    "waiting",
                    "lines",
                )
            ):
                pages = _talk_pages(payload)
                self._pending[session] = (run, pages)
                return pages[0]
            return payload

        async def _confirm(self, reader: Attachment, batch: str) -> None:
            _require_run(reader)
            held = self._pending.get(reader.session)
            if held is not None and held[1][0].get("batch_id") == batch:
                held[1].popleft()
                if not held[1]:
                    del self._pending[reader.session]


def _encode(value: JsonValue) -> str:
    """Encode validated wire data without converting unknown objects to text."""
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _talk_pages(payload: dict[str, JsonValue]) -> deque[dict[str, JsonValue]]:
    """Keep ordinary replies intact and page oversized terminal text without loss."""
    if len(_encode(payload).encode("utf-8")) <= READ_BUDGET_BYTES:
        return deque([{**payload, "batch_id": str(uuid4())}])
    # Reserve half the payload for each stream. Raw controls can expand to
    # six bytes. Already encoded JSON has no raw controls (four bytes at most).
    text = str(payload["text"])
    encoded = _encode(payload["data"])
    total = max(_page_count(text, 6), _page_count(encoded, 4))
    pages: deque[dict[str, JsonValue]] = deque()
    for index in range(total):
        data: dict[str, JsonValue] = {
            "json_fragment": _part(encoded, index, total),
            "index": index + 1,
            "total": total,
        }
        pages.append(
            {
                "text": _part(text, index, total),
                "data": data,
                "error": payload["error"],
                "batch_id": str(uuid4()),
                "more": total - index - 1,
            }
        )
    return pages


def _page_count(value: str, bytes_per_character: int) -> int:
    limit = max(1, READ_BUDGET_BYTES // (2 * bytes_per_character))
    return (len(value) + limit - 1) // limit


def _part(value: str, index: int, total: int) -> str:
    """Distribute both streams across the same pages without splitting UTF-8."""
    return value[len(value) * index // total : len(value) * (index + 1) // total]


def _require_run(reader: Attachment) -> None:
    if not reader.owns_run or not reader.session.holds_read(reader):
        raise RefusalError.of(ErrorCode.SESSION_REPLACED, "Inactive Talk reader")
