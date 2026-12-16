"""Why biffd gave no answer, in words that name no other user."""

from __future__ import annotations

from fastmcp.exceptions import ToolError

from biff.client.errors import DaemonError
from biff.mcp.biffd_refused import BiffdRefusedError
from biff.wire.frame_reply import ErrorCode
from biff.wire.unloggable import UnloggableError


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

    assert UnloggableError.traceable(refusal) is None
    assert UnloggableError.traceable(local) is local


def test_an_account_traces_a_local_failure_and_never_a_refusal() -> None:
    local = _wrapped(ConnectionError("no port file"))
    refused = _wrapped(DaemonError(ErrorCode.SESSION_CONFLICT, "private-login"))

    assert BiffdRefusedError.account(local).trace is local
    assert BiffdRefusedError.account(refused).trace is None


def _refusal_then_local() -> ToolError:
    """Return a tool error from a local failure raised while a refusal unwound."""
    try:
        try:
            raise DaemonError(ErrorCode.SESSION_CONFLICT, "belongs to private-login")
        except DaemonError:
            msg = "while refused"
            raise ToolError(msg) from OSError("disk")
    except ToolError as exc:
        return exc
    raise AssertionError


def test_a_refusal_in_the_context_of_a_tool_error_is_still_a_refusal() -> None:
    failure = BiffdRefusedError.account(_refusal_then_local())

    assert (failure.refused, failure.why, failure.trace) == (
        True,
        "biffd answered session_conflict",
        None,
    )
