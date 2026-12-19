"""Wire the two harness transports into the daemon process."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, cast
from urllib.parse import unquote

from starlette.responses import PlainTextResponse, Response
from starlette.routing import Route

from biff.claude_code.channel_gates import EnvGate
from biff.claude_code.daemon_hooks import run_hook
from biff.daemon.mcp.transport import routes as mcp_routes
from biff.daemon.rest.api import body
from biff.wire.frame_reply import Reply

if TYPE_CHECKING:
    from starlette.requests import Request
    from starlette.routing import BaseRoute

    from biff.daemon.operations.core import DaemonCore
    from biff.daemon.rest.jobs import Jobs
    from biff.daemon.rest.proxy_auth import ProxyAuth


def _payload(request: Request, data: bytes) -> dict[str, object]:
    raw: object = json.loads(data)
    if not isinstance(raw, dict):
        raise ValueError("expected a hook object")
    payload = cast("dict[str, object]", raw)
    headers = request.headers
    for key in (
        "x-biff-session",
        "x-biff-run",
        "x-biff-cwd",
        "x-biff-channel-flags",
        "x-biff-plugin-root",
    ):
        if len(headers.getlist(key)) > 1:
            raise ValueError("duplicate identity header")
    session = headers.get("x-biff-session")
    if session and payload.setdefault("session_id", session) != session:
        raise ValueError("conflicting session identity")
    payload["claude_pid"] = headers.get("x-biff-run", "")
    payload.setdefault("cwd", headers.get("x-biff-cwd", ""))
    payload["hook_env"] = _hook_env(request)
    return payload


def _hook_env(request: Request) -> dict[str, str]:
    env = EnvGate.from_flags(request.headers.get("x-biff-channel-flags", ""))
    if root := request.headers.get("x-biff-plugin-root"):
        env["CLAUDE_PLUGIN_ROOT"] = unquote(root)
    return env


async def _invoke(event: str, payload: dict[str, object]) -> Reply:
    result = await run_hook(event, payload)
    return Reply(id=1, result=result)


def _request_key(request: Request) -> str:
    keys = request.headers.getlist("x-request-id")
    if len(keys) != 1 or not 1 <= len(keys[0].strip()) <= 128:
        raise ValueError("missing or invalid request key")
    return keys[0]


async def _dispatch(request: Request, jobs: Jobs) -> Response:
    key = _request_key(request)
    event = str(request.path_params["event"])
    payload = _payload(request, await body(request))
    session = payload.get("session_id", "")
    if not isinstance(session, str) or len(session) > 128:
        return Response(status_code=400)
    owner = (session, request.headers.get("x-biff-run", ""))
    try:
        job = jobs.start(
            (owner, key),
            1,
            (event, payload),
            lambda: asyncio.create_task(_invoke(event, payload)),
        )
    except LookupError:
        return Response(status_code=410)
    except ValueError:
        return Response(status_code=409)
    except BufferError:
        return Response(status_code=503)
    answer = await asyncio.shield(job.task)
    return PlainTextResponse(str(answer.result))


def routes(
    core: DaemonCore, token: str, auth: ProxyAuth, jobs: Jobs
) -> list[BaseRoute]:
    """Keep harness-specific imports at the daemon's entry point."""

    async def hook(request: Request) -> Response:
        if not auth.redeem(request.headers.getlist("authorization")):
            return Response(status_code=401)
        try:
            return await _dispatch(request, jobs)
        except (ValueError, RecursionError):
            return Response(status_code=400)
        except BufferError:
            return Response(status_code=413)
        except TimeoutError:
            return Response(status_code=408)

    return [
        *mcp_routes(core, token, auth.redeem),
        Route("/hooks/{event}", hook, methods=["POST"]),
    ]
