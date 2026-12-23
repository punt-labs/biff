"""A caller may narrow the set of sessions it can join, never widen it."""

from __future__ import annotations

import hmac
import json
import secrets
import time

import pytest

from biff.daemon.domain.refusal import RefusalError
from biff.daemon.domain.session_key import SessionKey
from biff.daemon.operations.account_auth import AccountAuth
from biff.daemon.operations.session_admission import check_held, check_new
from biff.wire.frame_client import Hello
from biff.wire.frame_reply import ErrorCode
from biff.wire.session_routing import SessionRouting


def test_only_a_current_proof_for_the_enrolled_account_is_accepted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = secrets.token_bytes(32)
    monkeypatch.setenv("BIFFD_ACCOUNT_KEYS", json.dumps({"devin": key.hex()}))
    policy = AccountAuth()
    clock = 1_800_000_000
    monkeypatch.setattr(time, "time", lambda: float(clock))

    def proof(event: str, issued: int) -> str:
        stamp = f"{issued}.{secrets.token_hex(16)}"
        fields = ["biff-account-v1", "devin", event, "s", "7", "/r", stamp]
        digest = hmac.digest(key, json.dumps(fields).encode(), "sha256").hex()
        return f"{stamp}.{digest}"

    def start(issued: int) -> Hello:
        return Hello(
            client="hook",
            user="devin",
            mac="0" * 64,
            cwd="/r",
            session_id="s",
            main_agent_id="7",
            expected_session_key=SessionRouting("s").session_key("devin"),
            account_proof=proof("session-start", issued),
            rollback_proof=proof("session-end", clock),
        )

    valid = start(clock - 29)
    for bad in (
        start(clock - 30),
        start(clock + 1),
        valid.model_copy(update={"rollback_proof": proof("session-end", clock - 30)}),
        valid.model_copy(update={"cwd": "/elsewhere"}),
        valid.model_copy(update={"main_agent_id": "8"}),
        valid.model_copy(update={"ends": True}),
        valid.model_copy(update={"current_run_only": True}),
    ):
        with pytest.raises(RefusalError):
            policy.require(bad, "devin", None)
    policy.require(valid, "devin", None)
    with pytest.raises(RefusalError):
        policy.require(valid, "devin", None)
    # A new daemon without the grant must not trust even a fresh proof.
    with pytest.raises(RefusalError):
        AccountAuth().require(start(clock), "devin", None)


def test_a_shell_cannot_use_an_agent_mailbox_as_its_own() -> None:
    hello = Hello(
        client="cli",
        mac="0" * 64,
        cwd="/checkout",
        session_id="shared",
        main_agent_id="one",
        expected_session_key=SessionRouting("shared").session_key("kai"),
    )
    with pytest.raises(RefusalError) as error:
        check_new(hello, "kai", SessionKey.of(hello), None)
    assert error.value.reply_error.code == ErrorCode.SESSION_CONFLICT


def test_a_prompt_cannot_claim_an_unassigned_run_even_without_a_mailbox() -> None:
    hello = Hello(
        client="hook",
        mac="0" * 64,
        cwd="/checkout",
        session_id="shared",
        main_agent_id="one",
        current_run_only=True,
    )
    with pytest.raises(RefusalError) as missing:
        check_new(hello, "kai", SessionKey.of(hello), None)
    assert missing.value.reply_error.code == ErrorCode.SESSION_ENDED
    with pytest.raises(RefusalError) as unassigned:
        check_held(hello, SessionRouting("shared").session_key("kai"), hello.cwd, "")
    assert unassigned.value.reply_error.code == ErrorCode.SESSION_REPLACED
