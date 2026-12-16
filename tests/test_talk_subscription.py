"""Tests for ``biff.daemon.operations.talk_subscription``:
the confirmed-subscription flag."""

from __future__ import annotations

from biff.daemon.operations.talk_subscription import TalkSubscription


def test_a_new_subscription_is_not_live() -> None:
    assert not TalkSubscription().live


def test_confirming_makes_it_live_and_losing_ends_it() -> None:
    subscription = TalkSubscription()
    subscription.confirm()
    assert subscription.live
    subscription.lose()
    assert not subscription.live
