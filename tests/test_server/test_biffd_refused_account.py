"""Why biffd gave no answer, in words that name no other user."""

from __future__ import annotations

from fastmcp.exceptions import ToolError

from biff.client.connection import DaemonError
from biff.frame_reply import ErrorCode
from biff.server.daemon_calls import BiffdRefusedError


def _wrapped(cause: Exception) -> ToolError:
    error = ToolError(str(cause))
    error.__cause__ = cause
    return error


def test_a_refusal_carries_only_its_code() -> None:
    refusal = DaemonError(ErrorCode.SESSION_CONFLICT, "belongs to private-login")

    failure = BiffdRefusedError.account(_wrapped(refusal))

    assert (failure.refused, failure.why) == (True, "biffd answered session_conflict")


def test_a_local_failure_carries_its_type_and_text() -> None:
    failure = BiffdRefusedError.account(_wrapped(ConnectionError("no port file")))

    assert (failure.refused, failure.why) == (False, "ConnectionError: no port file")


def test_a_tool_error_with_no_cause_is_local() -> None:
    assert not BiffdRefusedError.account(
        ToolError("this call named no session")
    ).refused


def test_a_refusal_gives_no_traceback_and_a_local_failure_does() -> None:
    refusal = DaemonError(ErrorCode.SESSION_CONFLICT, "belongs to private-login")
    local = ConnectionError("no port file")

    assert DaemonError.traceable(refusal) is None
    assert DaemonError.traceable(local) is local
