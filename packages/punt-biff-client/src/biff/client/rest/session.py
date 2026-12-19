"""Commands and delivery confirmations for one live biffd session."""

from __future__ import annotations

import asyncio
import json
import re
from typing import TYPE_CHECKING, Self, final
from uuid import uuid4

import httpx2

from biff.client.errors import ConnectionLostError, RequestTimeoutError
from biff.wire.frame_base import MAX_FRAME_BYTES, PROTOCOL_VERSION
from biff.wire.frame_reply import Reply
from biff.wire.frames import Frames
from biff.wire.log_hint import LOG_HINT

if TYPE_CHECKING:
    from biff.wire.frame_client import Request

__all__ = ["RestSession", "reply_timeout"]

_SEGMENT = re.compile(r"[a-zA-Z0-9_-]{1,128}")


def reply_timeout(what: str, seconds: float) -> RequestTimeoutError:
    """Name the operation and the time allowed for its reply."""
    msg = (
        f"{what} got no reply from biffd within {seconds:g}s; "
        f"it may be stuck on a slow relay ({LOG_HINT})"
    )
    return RequestTimeoutError(msg)


@final
class RestSession:
    """Send the binding only to the loopback port that issued it."""

    __slots__ = ("_client_id", "_http", "_port")

    _http: httpx2.AsyncClient
    _client_id: str
    _port: int

    def __new__(cls, port: int, binding: str) -> Self:
        """Bind the HTTP client to the authenticated daemon's port.

        Raises:
            ValueError: The port is not a TCP port number.
            ConnectionLostError: The binding is not a URL-safe token.
        """
        if type(port) is not int or not 1 <= port <= 65535:
            msg = "invalid biffd loopback port"
            raise ValueError(msg)
        if not _SEGMENT.fullmatch(binding):
            msg = "biffd sent an invalid session binding"
            raise ConnectionLostError(msg)
        self = super().__new__(cls)
        self._port = port
        self._client_id = uuid4().hex
        self._http = httpx2.AsyncClient(
            base_url=f"http://127.0.0.1:{port}",
            headers={
                "Authorization": f"Bearer {binding}",
                "Accept-Encoding": "identity",
            },
            trust_env=False,
            follow_redirects=False,
            timeout=None,  # DaemonClient bounds the entire call, including polling.
        )
        return self

    @classmethod
    def negotiated(cls, port: int, hello: Reply) -> Self:
        """Require a session binding on the hello reply.

        Raises:
            ConnectionLostError: The binding cannot be used as a bearer token.
        """
        result = hello.result
        binding = result.get("binding") if isinstance(result, dict) else None
        if hello.id != 0 or not isinstance(binding, str):
            msg = "biffd did not bind the session during hello"
            raise ConnectionLostError(msg)
        return cls(port, binding)

    def event_headers(self, client_id: str | None = None) -> dict[str, str]:
        """Share the short-lived session capability, never the daemon token.

        Raises:
            ValueError: The watcher ID is not a valid instance name.
        """
        if client_id is None:
            client_id = self._client_id
        elif not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", client_id):
            msg = "invalid biffd watcher id"
            raise ValueError(msg)
        binding = self._http.headers["Authorization"].removeprefix("Bearer ")
        return {"Authorization": f"Session {binding}", "X-Biff-Client-Id": client_id}

    @property
    def events_url(self) -> str:
        """Return the verified loopback endpoint for notifications."""
        return f"ws://127.0.0.1:{self._port}/events"

    async def close(self) -> None:
        """Release pooled HTTP connections when the WebSocket closes."""
        await self._http.aclose()

    async def command(
        self, request: Request, idempotency_key: str | None = None
    ) -> Reply:
        """Post once and poll the returned job until the reply arrives.

        Raises:
            ValueError: The method, retry key or frame size is invalid.
            ConnectionLostError: The daemon returned an invalid or unrelated reply.
        """
        if not _SEGMENT.fullmatch(request.method):
            msg = "invalid biffd command name"
            raise ValueError(msg)
        body = Frames.encode(request).encode()
        if len(body) > MAX_FRAME_BYTES:
            msg = "biffd request exceeds the frame limit"
            raise ValueError(msg)
        key = str(uuid4()) if idempotency_key is None else idempotency_key
        if not re.fullmatch(r"[!-~]{1,128}", key):
            msg = "invalid biffd idempotency key"
            raise ValueError(msg)
        status, data = await self._send(
            "POST", f"/commands/{request.method}", body, key
        )
        expected = request.id
        if status == 202:
            job, expected = self._job(data)
            data = await self._poll(job, expected)
        reply = self._reply(data, expected)
        # A retry shares the first attempt's job, but this call owns its ack.
        return reply.model_copy(update={"id": request.id})

    async def _poll(self, job: str, expected: int) -> bytes:
        while True:
            await asyncio.sleep(0.05)
            status, data = await self._send("GET", f"/jobs/{job}")
            if status == 200:
                return data
            if self._job(data) != (job, expected):
                msg = "biffd changed the pending job receipt"
                raise ConnectionLostError(msg)

    @staticmethod
    def _reply(data: bytes, expected: int) -> Reply:
        try:
            # Coercing a JSON boolean or string to an integer can match the wrong ID.
            reply = Reply.model_validate_json(data, strict=True)
        except ValueError as exc:
            msg = "biffd sent an unreadable command reply"
            raise ConnectionLostError(msg) from exc
        if (
            not {"version", "type"} <= reply.model_fields_set
            or reply.id != expected
            or reply.version != PROTOCOL_VERSION
        ):
            msg = "biffd sent a mismatched command reply"
            raise ConnectionLostError(msg)
        return reply

    async def confirm(self, request_id: int) -> None:
        """Confirm delivery of a reply on this session only."""
        await self._send("POST", f"/acks/{request_id}")

    @staticmethod
    def _job(data: bytes) -> tuple[str, int]:
        try:
            document: object = json.loads(data)
        except (ValueError, RecursionError) as exc:
            msg = "biffd sent an unreadable job"
            raise ConnectionLostError(msg) from exc
        match document:
            case {"job_id": str(job), "request_id": int(original)} if (
                _SEGMENT.fullmatch(job) and type(original) is int and original > 0
            ):
                return job, original
            case _:
                msg = "biffd sent an invalid job id"
                raise ConnectionLostError(msg)

    async def _send(
        self, method: str, path: str, body: bytes | None = None, key: str = ""
    ) -> tuple[int, bytes]:
        headers = {}
        if body is not None:
            headers = {
                "Content-Type": "application/json",
                "Idempotency-Key": key,
            }
        expected = (204,) if path.startswith("/acks/") else (200, 202)
        try:
            async with self._http.stream(
                method, path, content=body, headers=headers
            ) as response:
                status = response.status_code
                if status not in expected:
                    msg = f"biffd returned HTTP {status}"
                    if status in (401, 410):
                        msg += "; session binding lost"
                    raise ConnectionLostError(msg)
                data = bytearray()
                async for chunk in response.aiter_raw():
                    if len(data) + len(chunk) > MAX_FRAME_BYTES:
                        msg = "biffd reply exceeds the frame limit"
                        raise ConnectionLostError(msg)
                    data.extend(chunk)
                return status, bytes(data)
        except (httpx2.HTTPError, httpx2.InvalidURL) as exc:
            msg = "biffd HTTP connection failed"
            raise ConnectionLostError(msg) from exc
