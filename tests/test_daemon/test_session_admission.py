"""A caller may narrow the set of sessions it can join, never widen it."""

from __future__ import annotations

import pytest

from biff.daemon.domain.refusal import RefusalError
from biff.daemon.domain.session_key import SessionKey
from biff.daemon.operations.session_admission import check_held, check_new
from biff.wire.frame_client import Hello
from biff.wire.frame_reply import ErrorCode
from biff.wire.session_routing import SessionRouting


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
