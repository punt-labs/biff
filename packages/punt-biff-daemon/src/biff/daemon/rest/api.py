"""One POST route per Biff operation; only the authenticated caller can confirm."""

from __future__ import annotations

import asyncio
from functools import partial
from typing import TYPE_CHECKING, Self, final

from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from biff.daemon.rest.jobs import Jobs
from biff.wire.frame_ack import Ack
from biff.wire.frame_base import MAX_FRAME_BYTES, PROTOCOL_VERSION
from biff.wire.frame_client import Request as Call
from biff.wire.frame_reply import Reply
from biff.wire.frames import FrameError, Frames

if TYPE_CHECKING:
    from starlette.datastructures import Headers
    from starlette.requests import Request

    from biff.daemon.operations.attachment import Attachment
    from biff.daemon.operations.request_answerer import RequestAnswerer
    from biff.daemon.rest.jobs import Job

type Binding = tuple[Attachment, RequestAnswerer]
_ASYNC = frozenset({"write", "channel_check"})


async def body(request: Request) -> bytes:
    """Limit both chunked and fixed-size uploads before parsing."""
    data = bytearray()
    async with asyncio.timeout(10):
        async for chunk in request.stream():
            if len(data) + len(chunk) > MAX_FRAME_BYTES:
                raise BufferError("request too large")
            data.extend(chunk)
    return bytes(data)


def _is_cancelled_by_caller() -> bool:
    """Return whether the running handler itself was cancelled, not a task it awaits."""
    task = asyncio.current_task()
    return task is not None and task.cancelling() > 0


def _result(reply: Reply) -> Response:
    return Response(Frames.encode(reply), media_type="application/json")


@final
class Rest:
    """HTTP requests borrow the attachment held by the authenticated session."""

    __slots__ = ("_bindings", "_jobs", "_names", "_queries", "_stopping")

    _queries: set[asyncio.Task[Reply]]
    _stopping: bool

    _bindings: dict[str, Binding]
    _jobs: Jobs
    _names: tuple[str, ...]

    def __new__(cls, names: tuple[str, ...], jobs: Jobs) -> Self:
        """Share the daemon's command names and create a private job registry."""
        self = super().__new__(cls)
        self._bindings = {}
        self._queries = set()
        self._stopping = False
        self._jobs = jobs
        self._names = names
        return self

    @property
    def bindings(self) -> dict[str, Binding]:
        """Return the bindings the session listener grants and revokes."""
        return self._bindings

    async def close(self) -> None:
        """Stop jobs when the service stops."""
        self.stop()
        self._bindings.clear()
        await self._jobs.close()

    def stop(self) -> None:
        """Release HTTP waiters; hand-back owns uncancellable mail fetches."""
        self._stopping = True
        for task in self._queries:
            task.cancel()

    def routes(self) -> list[Route]:
        """Expose the same method registry to all clients."""
        return [
            Route("/commands/{method}", self.command, methods=["POST"]),
            Route("/jobs/{job_id}", self.job, methods=["GET"]),
            Route("/acks/{identifier:int}", self.confirm, methods=["POST"]),
        ]

    def binding(self, headers: Headers, scheme: str = "Bearer ") -> Binding | None:
        """Resolve an HTTP or watch request against its live attachment."""
        values = headers.getlist("authorization")
        if len(values) != 1 or not values[0].startswith(scheme):
            return None
        binding = self._bindings.get(values[0][len(scheme) :])
        if self._stopping or binding is None or not binding[0].is_current:
            return None
        return binding

    async def command(self, request: Request) -> Response:
        """Derive the caller from the binding, never the request body."""
        if not self.binding(request.headers):
            return Response(status_code=401)
        call = await self._read_call(request)
        if isinstance(call, Response):
            return call
        binding = self.binding(request.headers)
        if binding is None:
            return Response(status_code=410)
        if (
            call.method != request.path_params["method"]
            or call.version != PROTOCOL_VERSION
        ):
            return Response(status_code=400)
        return await self._execute(request, call, binding)

    @staticmethod
    async def _read_call(request: Request) -> Call | Response:
        """Decode the body into a call, or the refusal that answers it."""
        try:
            call = Frames.decode((await body(request)).decode())
        except (FrameError, UnicodeDecodeError):
            return Response(status_code=400)
        except BufferError:
            return Response(status_code=413)
        except TimeoutError:
            return Response(status_code=408)
        return call if isinstance(call, Call) else Response(status_code=400)

    async def _execute(
        self, request: Request, call: Call, binding: Binding
    ) -> Response:
        if binding[1].is_query(call) or call.method not in self._names:
            task = binding[1].submit(call)
            self._queries.add(task)
            try:
                return _result(await task)
            except asyncio.CancelledError:
                if self._stopping and not _is_cancelled_by_caller():
                    return Response(status_code=503)
                raise
            finally:
                self._queries.discard(task)
        return await self._change(request, call, binding)

    async def _change(self, request: Request, call: Call, binding: Binding) -> Response:
        job = self._start(request, call, binding)
        if isinstance(job, Response):
            return job
        if call.method in _ASYNC:
            return JSONResponse(job.receipt(), status_code=202)
        try:
            reply = await asyncio.shield(job.task)
        except asyncio.CancelledError:
            if job.task.cancelled() and not _is_cancelled_by_caller():
                return Response(status_code=410)
            raise
        return _result(reply.model_copy(update={"id": call.id}))

    def _start(self, request: Request, call: Call, binding: Binding) -> Job | Response:
        """Reserve the call's job, or return the refusal that answers it."""
        attachment, answerer = binding
        ids = request.headers.getlist("idempotency-key")
        if len(ids) != 1 or not 1 <= len(ids[0].strip()) <= 128:
            return Response(status_code=400)
        try:
            return self._jobs.start(
                (Jobs.owner(attachment), ids[0]),
                call.id,
                (call.method, call.params),
                partial(answerer.submit, call),
            )
        except LookupError:
            return Response(status_code=410)
        except ValueError:
            return Response(status_code=409)
        except BufferError:
            return Response(status_code=503)

    async def job(self, request: Request) -> Response:
        """Poll an accepted operation without repeating it."""
        binding = self.binding(request.headers)
        if binding is None:
            return Response(status_code=401)
        job = self._jobs.lookup(Jobs.owner(binding[0]), request.path_params["job_id"])
        if job is None:
            return Response(status_code=404)
        if not job.task.done():
            return JSONResponse(job.receipt(), status_code=202)
        return _result(job.task.result())

    async def confirm(self, request: Request) -> Response:
        """Confirm a delivered read independently of notification receipts."""
        binding = self.binding(request.headers)
        if binding is None:
            return Response(status_code=401)
        if request.path_params["identifier"] < 1:
            return Response(status_code=400)
        confirmed = await binding[1].confirm(Ack(id=request.path_params["identifier"]))
        return Response(status_code=204 if confirmed else 503)
