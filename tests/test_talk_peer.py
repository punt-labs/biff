"""Tests for ``biff.daemon.domain.talk_peer``:
the session at the other end of a talk."""

from __future__ import annotations

from biff.daemon.domain.talk_peer import TalkPeer


def test_the_display_address_joins_user_and_tty() -> None:
    assert TalkPeer("eric", "tty3", "eric:abc").display == "eric:tty3"


def test_the_display_address_is_the_bare_user_without_a_tty() -> None:
    assert TalkPeer("eric", "", "eric:abc").display == "eric"
