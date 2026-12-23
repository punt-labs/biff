"""Check a caller's constraints under the session lock, before changing state."""

from __future__ import annotations

from typing import TYPE_CHECKING

from biff.daemon.domain.refusal import RefusalError
from biff.daemon.operations.account_auth import AccountAuth
from biff.wire.frame_reply import ErrorCode
from biff.wire.session_routing import SessionRouting

if TYPE_CHECKING:
    from biff.daemon.domain.session_key import SessionKey
    from biff.wire.frame_client import Hello


def account_policy() -> AccountAuth:
    """Create a fresh proof cache for one daemon session table."""
    return AccountAuth()


def _check_mailbox(hello: Hello, mailbox: str) -> None:
    if not hello.main_agent_id or hello.expected_session_key != mailbox:
        msg = "session does not match the expected mailbox or run"
        raise RefusalError.of(ErrorCode.SESSION_CONFLICT, msg)


def _check_run(hello: Hello, run: str) -> None:
    if hello.current_run_only and (
        not hello.main_agent_id or hello.main_agent_id != run
    ):
        msg = "the prompt does not belong to the current run"
        raise RefusalError.of(ErrorCode.SESSION_REPLACED, msg)


def check_held(hello: Hello, mailbox: str, cwd: str, run: str) -> None:
    """Compare with the held account, not a fresh checkout default."""
    _check_run(hello, run)
    if hello.expected_session_key is not None:
        _check_mailbox(hello, mailbox)
    elif hello.account_proof is None:
        return
    if hello.cwd != cwd:
        msg = "session does not match the expected directory"
        raise RefusalError.of(ErrorCode.SESSION_CONFLICT, msg)


def check_new(
    hello: Hello, user: str, key: SessionKey, registration: str | None
) -> None:
    """Reject a prompt, reconnect or mailbox mismatch before acquiring a relay."""
    if hello.current_run_only or registration:
        msg = "no active session for the prompt or reconnect"
        raise RefusalError.of(ErrorCode.SESSION_ENDED, msg)
    if hello.expected_session_key is None:
        return
    routing = SessionRouting(key.session_id, role=key.role)
    _check_mailbox(hello, routing.session_key(user))
