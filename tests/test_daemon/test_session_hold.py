"""Tests for the session's ended flag and idle clock."""

from __future__ import annotations

from biff.daemon.operations.session_hold import SessionLife


def test_a_new_life_is_not_ended() -> None:
    assert not SessionLife().is_ended


def test_mark_ended_ends_it() -> None:
    life = SessionLife()
    life.mark_ended()
    assert life.is_ended


def test_rest_for_counts_the_seconds_already_dormant() -> None:
    life = SessionLife()
    life.rest_for(30.0)
    assert life.idle_for() >= 30.0


def test_mark_idle_restarts_the_dormancy_count() -> None:
    life = SessionLife()
    life.rest_for(30.0)
    life.mark_idle()
    assert life.idle_for() < 5.0
