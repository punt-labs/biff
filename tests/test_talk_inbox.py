"""Tests for ``biff.daemon.operations.talk_inbox``:
received frames and drained invites."""

from __future__ import annotations

from biff.daemon.operations.talk_inbox import TalkInbox
from biff.wire.talk_types import TalkNotification


def _invite(user: str, key: str) -> TalkNotification:
    return TalkNotification.from_payload(
        {
            "type": "invite",
            "from": user,
            "from_tty": "tty1",
            "from_key": key,
            "to_key": "kai:abc",
            "body": "hi",
        }
    )


def test_a_queued_invite_counts_before_it_is_drained() -> None:
    inbox = TalkInbox()
    inbox.queue.push(_invite("eric", "eric:def"))
    assert (inbox.queued, inbox.queued_invite_users) == (1, ("eric",))
    assert inbox.pending_invites == {}


def test_absorbing_moves_a_queued_invite_to_pending() -> None:
    inbox = TalkInbox()
    inbox.queue.push(_invite("eric", "eric:def"))
    inbox.absorb_invites()
    assert inbox.queued == 0
    assert set(inbox.pending_invites) == {"eric"}


def test_a_matching_withdrawal_cancels_a_queued_invite() -> None:
    inbox = TalkInbox()
    inbox.queue.push(_invite("eric", "eric:def"))
    assert inbox.withdraw("eric", "eric:def")
    assert inbox.queued == 0


def test_a_withdrawal_from_another_session_cancels_nothing() -> None:
    inbox = TalkInbox()
    inbox.queue.push(_invite("eric", "eric:def"))
    assert not inbox.withdraw("eric", "eric:other")
    assert inbox.queued == 1


def test_consuming_an_invite_removes_it() -> None:
    inbox = TalkInbox()
    inbox.queue.push(_invite("eric", "eric:def"))
    inbox.absorb_invites()
    invite = inbox.consume_pending_invite("eric")
    assert invite is not None
    assert invite.session_key == "eric:def"
    assert inbox.consume_pending_invite("eric") is None
