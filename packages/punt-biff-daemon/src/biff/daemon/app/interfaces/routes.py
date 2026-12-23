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
from biff.daemon.domain.session_key import SessionKey
from biff.daemon.mcp.proxy_identity import valid_directory, validate_headers
from biff.daemon.mcp.transport import routes as mcp_routes
from biff.daemon.rest.api import body
from biff.wire.frame_reply import Reply
from biff.wire.session_routing import ID_RE

if TYPE_CHECKING:
    from starlette.requests import Request
    from starlette.routing import BaseRoute

    from biff.daemon.operations.core import DaemonCore
    from biff.daemon.rest.jobs import Jobs
    from biff.daemon.rest.proxy_auth import ProxyAuth


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate hook field")
    return fields


def _bind_identity(request: Request, payload: dict[str, object]) -> None:
    headers = request.headers
    for header, field in (("x-biff-session", "session_id"), ("x-biff-cwd", "cwd")):
        value = headers.get(header)
        if value is not None and payload.setdefault(field, value) != value:
            raise ValueError("conflicting hook identity")
    if "cwd" in payload and not valid_directory(payload["cwd"]):
        raise ValueError("invalid hook directory")


def _hook_run(request: Request) -> str:
    run = request.headers.get("x-biff-run", "")
    if "x-biff-run" in request.headers and not run.isdecimal():
        raise ValueError("invalid hook run")
    return run


def _account(event: str, payload: dict[str, object]) -> None:
    if not {"user", "account_proof"}.intersection(payload):
        return
    if event not in {"session-start", "session-end", "unread-nudge"}:
        raise ValueError("unsupported mailbox declaration")
    user = payload.get("user")
    if not isinstance(user, str):
        raise ValueError("invalid mailbox request")
    if (
        not isinstance(payload.get("account_proof"), str)
        or "expected_session_key" not in payload
    ):
        raise ValueError("missing account proof or mailbox constraint")


def _payload(request: Request, data: bytes) -> dict[str, object]:
    validate_headers(request.headers)
    raw: object = json.loads(data, object_pairs_hook=_unique)
    if not isinstance(raw, dict):
        raise ValueError("expected a hook object")
    payload = cast("dict[str, object]", raw)
    _account(request.path_params["event"], payload)
    for key in ("x-biff-channel-flags", "x-biff-plugin-root"):
        if len(request.headers.getlist(key)) > 1:
            raise ValueError("duplicate identity header")
    _bind_identity(request, payload)
    payload["claude_pid"] = _hook_run(request)
    payload["hook_env"] = _hook_env(request)
    return payload


def _hook_env(request: Request) -> dict[str, str]:
    env = EnvGate.from_flags(request.headers.get("x-biff-channel-flags", ""))
    if root := request.headers.get("x-biff-plugin-root"):
        env["CLAUDE_PLUGIN_ROOT"] = unquote(root)
    return env


async def _registration(
    core: DaemonCore, payload: dict[str, object], result: str
) -> str:
    refused = json.dumps({"registered": False}) + "\n"
    if not result or json.loads(result) != {"registered": True}:
        return refused
    key = SessionKey.for_agent(_session(payload))
    expected = (
        payload["expected_session_key"],
        payload.get("cwd"),
        payload["claude_pid"],
    )
    # An end keeps the record visible until relay cleanup finishes.
    async with core.sessions.guard(key):
        held = core.sessions.snapshot().get(key)
        if held is None or held.life.is_ended:
            return refused
        if (held.context.session_key, held.cwd, held.run) != expected:
            return refused
        reference = held.life.proxy.register(held.run)
    return json.dumps({"registered": True, "registration": reference}) + "\n"


async def _invoke(core: DaemonCore, event: str, payload: dict[str, object]) -> Reply:
    result = await run_hook(event, payload)
    if event == "session-start" and "expected_session_key" in payload:
        result = await _registration(core, payload, result)
    return Reply(id=1, result=result)


def _request_key(request: Request) -> str:
    keys = request.headers.getlist("x-request-id")
    if len(keys) != 1 or not 1 <= len(keys[0].strip()) <= 128:
        raise ValueError("missing or invalid request key")
    return keys[0]


def _session(payload: dict[str, object]) -> str:
    if "session_id" not in payload:
        return ""
    session = payload["session_id"]
    if not isinstance(session, str) or not ID_RE.fullmatch(session):
        raise ValueError("invalid hook session")
    return session


async def _dispatch(request: Request, jobs: Jobs, core: DaemonCore) -> Response:
    key = _request_key(request)
    event = str(request.path_params["event"])
    payload = _payload(request, await body(request))
    owner = (_session(payload), request.headers.get("x-biff-run", ""))
    try:
        job = jobs.start(
            (owner, key),
            1,
            (event, payload),
            lambda: asyncio.create_task(_invoke(core, event, payload)),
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
            return await _dispatch(request, jobs, core)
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
