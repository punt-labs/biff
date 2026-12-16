"""The pending-invite set: one invite per user, bounded, aged out, never forged."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from biff.daemon.domain.pending_invites import (
    MAX_PENDING_INVITES,
    PendingInvites,
    Restored,
)
from biff.wire.invite_expiry import InviteExpiry
from biff.wire.talk_types import TalkNotification

if TYPE_CHECKING:
    import pytest


_NEVER = InviteExpiry(1e9)
"""An expiry no invite in these tests reaches."""


def _invite(user: str, key: str) -> TalkNotification:
    return TalkNotification.from_payload(
        {
            "type": "invite",
            "from": user,
            "from_tty": "tty2",
            "from_key": key,
            "body": "",
            "to_key": "kai:kaihex01",
        }
    )


def test_a_newer_invite_from_a_user_supersedes_the_older() -> None:
    invites = PendingInvites()
    invites.record(_invite("eric", "eric:old00001"), arrived=1.0)
    invites.record(_invite("eric", "eric:new00002"), arrived=2.0)
    assert invites.snapshot()["eric"].session_key == "eric:new00002"
    assert len(invites) == 1


def test_an_invite_that_names_no_session_is_not_recorded() -> None:
    invites = PendingInvites()
    invites.record(_invite("eric", ""), arrived=1.0)
    assert len(invites) == 0


def test_at_the_bound_a_new_inviter_evicts_the_oldest_by_arrival() -> None:
    invites = PendingInvites()
    for n in range(MAX_PENDING_INVITES):
        invites.record(_invite(f"u{n:03d}", f"u{n:03d}:key{n:05d}"), arrived=10.0 + n)
    invites.record(_invite("u000", "u000:refresh1"), arrived=500.0)  # supersedes
    invites.record(_invite("late", "late:key00001"), arrived=600.0)
    users = invites.snapshot()
    assert len(users) == MAX_PENDING_INVITES
    assert ("u000" in users, "u001" in users, "late" in users) == (True, False, True)


def test_a_withdrawal_from_another_session_changes_nothing() -> None:
    invites = PendingInvites()
    invites.record(_invite("eric", "eric:live0001"), arrived=1.0)
    assert not invites.withdraw("eric", "eric:stale001")
    assert invites.withdraw("eric", "eric:live0001")
    assert len(invites) == 0


def test_consuming_a_session_drops_its_invites_by_key_alone() -> None:
    """Whatever user an entry names, the session key decides; others stay."""
    invites = PendingInvites()
    invites.record(_invite("eric", "eric:live0001"), arrived=1.0)
    invites.record(_invite("mallory", "eric:live0001"), arrived=2.0)
    invites.record(_invite("zed", "zed:other001"), arrived=3.0)
    invites.consume_session("eric:live0001")
    assert list(invites.snapshot()) == ["zed"]


def test_a_restored_invite_never_replaces_a_newer_one() -> None:
    invites = PendingInvites()
    invites.record(_invite("eric", "eric:old00001"), arrived=1.0)
    taken = invites.pop("eric")
    assert taken is not None
    invites.record(_invite("eric", "eric:new00002"), arrived=2.0)
    invites.restore(taken, _NEVER, 0.0)
    assert invites.snapshot()["eric"].session_key == "eric:new00002"
    assert invites.pop("nobody") is None


def test_age_out_drops_only_invites_past_the_ttl() -> None:
    invites = PendingInvites()
    invites.record(_invite("old", "old:key00001"), arrived=0.0)
    invites.record(_invite("new", "new:key00001"), arrived=9.0)
    invites.age_out(InviteExpiry(5.0), 10.0)
    assert list(invites.snapshot()) == ["new"]


def test_a_restore_at_the_bound_evicts_the_oldest_too(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A failed accept puts its invite back; a newer inviter filled the gap.

    The other inviter it crowds out is logged, as an arrival's eviction is.
    """
    invites = PendingInvites()
    for n in range(MAX_PENDING_INVITES):
        invites.record(_invite(f"u{n:03d}", f"u{n:03d}:key{n:05d}"), arrived=10.0 + n)
    taken = invites.pop("u050")
    assert taken is not None
    invites.record(_invite("late", "late:key00001"), arrived=600.0)
    with caplog.at_level(logging.INFO, logger="biff.daemon.domain.pending_invites"):
        invites.restore(taken, _NEVER, 0.0)
    users = invites.snapshot()
    assert len(users) == MAX_PENDING_INVITES
    assert ("u050" in users, "u000" in users, "late" in users) == (True, False, True)
    assert "u000" in caplog.text


def test_a_restore_of_the_oldest_at_the_bound_keeps_the_newer_inviter(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The invite put back is itself the oldest: it, not a newer one, is dropped.

    The drop is logged with its inviter, and the restore says the invite is gone.
    """
    invites = PendingInvites()
    for n in range(MAX_PENDING_INVITES):
        invites.record(_invite(f"u{n:03d}", f"u{n:03d}:key{n:05d}"), arrived=10.0 + n)
    taken = invites.pop("u000")
    assert taken is not None
    invites.record(_invite("late", "late:key00001"), arrived=600.0)
    with caplog.at_level(logging.INFO, logger="biff.daemon.domain.pending_invites"):
        kept = invites.restore(taken, _NEVER, 0.0).outcome
    users = invites.snapshot()
    assert len(users) == MAX_PENDING_INVITES
    assert ("u000" in users, "u001" in users, "late" in users) == (False, True, True)
    assert kept is Restored.DROPPED
    assert "u000" in caplog.text


def test_a_restore_that_fits_says_the_invite_is_kept() -> None:
    invites = PendingInvites()
    invites.record(_invite("eric", "eric:old00001"), arrived=1.0)
    taken = invites.pop("eric")
    assert taken is not None
    assert invites.restore(taken, _NEVER, 0.0).outcome is Restored.KEPT
    assert "eric" in invites.snapshot()


def test_a_restore_after_a_newer_invite_from_that_user_says_superseded() -> None:
    """A newer session of the user invited meanwhile: it stays, the taken one goes.

    The answer is not KEPT, since the invite the accept took cannot be
    accepted again; a retry would invite that session or accept the newer one.
    """
    invites = PendingInvites()
    invites.record(_invite("eric", "eric:old00001"), arrived=1.0)
    taken = invites.pop("eric")
    assert taken is not None
    invites.record(_invite("eric", "eric:new00002"), arrived=2.0)
    restoration = invites.restore(taken, _NEVER, 3.0)
    assert restoration.outcome is Restored.SUPERSEDED
    assert restoration.listed.session_key == "eric:new00002"
    assert invites.snapshot()["eric"].session_key == "eric:new00002"


def test_the_next_step_after_a_put_back_names_what_to_do() -> None:
    """Kept: try again.  Superseded: the command that accepts the newer invite."""
    invites = PendingInvites()
    invites.record(_invite("eric", "eric:old00001"), arrived=1.0)
    taken = invites.pop("eric")
    assert taken is not None
    assert invites.restore(taken, _NEVER, 2.0).next_step() == "try again."
    taken = invites.pop("eric")
    assert taken is not None
    invites.record(_invite("eric", "eric:new00002"), arrived=3.0)
    restoration = invites.restore(taken, _NEVER, 4.0)
    assert restoration.next_step() == (
        "eric invited you again from another session; "
        "talk eric:tty2 accepts that invite."
    )
    assert restoration.next_step(busy=True) == (
        "eric invited you again from another session; "
        "after talk_end (it withdraws your invite or ends your talk), "
        "talk eric:tty2 accepts that invite."
    )


def test_a_restore_names_the_invite_it_put_back() -> None:
    """The answer carries the invite listed, so no second look can miss it."""
    invites = PendingInvites()
    invites.record(_invite("eric", "eric:old00001"), arrived=1.0)
    taken = invites.pop("eric")
    assert taken is not None
    assert invites.restore(taken, _NEVER, 0.0).listed is taken


def test_a_restore_expired_and_crowded_out_says_it_expired() -> None:
    """An invite past its deadline is gone for that reason, whatever else holds."""
    invites = PendingInvites()
    for n in range(MAX_PENDING_INVITES):
        invites.record(_invite(f"u{n:03d}", f"u{n:03d}:key{n:05d}"), arrived=10.0 + n)
    taken = invites.pop("u000")
    assert taken is not None
    invites.record(_invite("late", "late:key00001"), arrived=600.0)
    restored = invites.restore(taken, InviteExpiry(100.0), 115.0).outcome
    assert restored is Restored.EXPIRED


def test_an_eviction_at_the_bound_is_logged_with_the_inviter(
    caplog: pytest.LogCaptureFixture,
) -> None:
    invites = PendingInvites()
    for n in range(MAX_PENDING_INVITES):
        invites.record(_invite(f"u{n:03d}", f"u{n:03d}:key{n:05d}"), arrived=10.0 + n)
    with caplog.at_level(logging.INFO, logger="biff.daemon.domain.pending_invites"):
        invites.record(_invite("late", "late:key00001"), arrived=600.0)
    assert "u000" in caplog.text


def test_a_restore_past_the_deadline_says_the_invite_is_gone() -> None:
    invites = PendingInvites()
    invites.record(_invite("eric", "eric:old00001"), arrived=1.0)
    taken = invites.pop("eric")
    assert taken is not None
    restored = invites.restore(taken, InviteExpiry(5.0), 10.0).outcome
    assert restored is Restored.EXPIRED
    assert len(invites) == 0
