"""A cancelled HTTP handler stays cancelled: the answer it owed is never sent."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

from starlette.requests import Request

from biff.daemon.rest.api import Rest
from biff.daemon.rest.jobs import Jobs
from biff.wire.frame_client import Request as Call

if TYPE_CHECKING:
    from starlette.responses import Response

    from biff.daemon.rest.api import Binding
    from biff.wire.frame_reply import Reply

_CALL = Call(id=1, method="who")


def _request() -> Request:
    return Request({"type": "http", "headers": [(b"idempotency-key", b"key-1")]})


class _Answerer:
    def __init__(self, task: asyncio.Task[Reply]) -> None:
        self._task = task

    def is_query(self, call: Call) -> bool:
        return call.method == "who"

    def submit(self, call: Call) -> asyncio.Task[Reply]:
        assert call.id == _CALL.id
        return self._task


def _binding(task: asyncio.Task[Reply]) -> Binding:
    attachment = SimpleNamespace(session=SimpleNamespace(life=object(), run="run-1"))
    answerer = _Answerer(task)
    return cast("Binding", (attachment, answerer))


async def _never() -> Reply:
    await asyncio.Event().wait()
    raise AssertionError("unreachable")


async def _outcome(handler: asyncio.Task[Response]) -> str:
    try:
        await handler
    except asyncio.CancelledError:
        return "cancelled"
    return "answered"


async def test_a_query_cancelled_while_stopping_still_raises_cancelled() -> None:
    rest = Rest((), Jobs())
    task = asyncio.ensure_future(_never())
    handler = asyncio.ensure_future(rest._execute(_request(), _CALL, _binding(task)))
    await asyncio.sleep(0)
    rest._stopping = True
    handler.cancel()
    assert await _outcome(handler) == "cancelled"


async def test_a_query_stopped_with_the_service_answers_503() -> None:
    rest = Rest((), Jobs())
    task = asyncio.ensure_future(_never())
    handler = asyncio.ensure_future(rest._execute(_request(), _CALL, _binding(task)))
    await asyncio.sleep(0)
    rest.stop()
    assert (await handler).status_code == 503


async def test_a_change_cancelled_with_its_job_still_raises_cancelled() -> None:
    rest = Rest((), Jobs())
    job = asyncio.ensure_future(_never())
    handler = asyncio.ensure_future(rest._change(_request(), _CALL, _binding(job)))
    await asyncio.sleep(0)
    job.cancel()
    handler.cancel()
    assert await _outcome(handler) == "cancelled"


async def test_a_change_whose_job_was_cancelled_answers_410() -> None:
    rest = Rest((), Jobs())
    job = asyncio.ensure_future(_never())
    handler = asyncio.ensure_future(rest._change(_request(), _CALL, _binding(job)))
    await asyncio.sleep(0)
    job.cancel()
    assert (await handler).status_code == 410
