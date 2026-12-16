"""SessionAddress finds the session a ``user:tty`` address names."""

from __future__ import annotations

from biff.daemon.domain.session_address import SessionAddress
from biff.wire.models import UserSession


def test_the_exact_tty_wins_over_a_tty_name() -> None:
    by_name = UserSession(user="eric", tty="aaa111", tty_name="bbb222")
    by_tty = UserSession(user="eric", tty="bbb222", tty_name="other")

    assert SessionAddress([by_name, by_tty]).find("eric", "bbb222") is by_tty


def test_a_tty_name_finds_its_session() -> None:
    row = UserSession(user="eric", tty="aaa111", tty_name="laptop")

    assert SessionAddress([row]).find("eric", "laptop") is row


def test_another_users_tty_is_not_found() -> None:
    row = UserSession(user="eric", tty="aaa111", tty_name="laptop")

    assert SessionAddress([row]).find("kai", "laptop") is None


def test_a_tty_name_shared_across_repos_resolves_to_the_local_repo() -> None:
    far = UserSession(user="eric", tty="aaa111", tty_name="laptop", repo="far")
    near = UserSession(user="eric", tty="bbb222", tty_name="laptop", repo="near")

    assert SessionAddress([far, near], "near").find("eric", "laptop") is near


def test_a_tty_name_shared_across_repos_with_no_local_match_takes_the_first() -> None:
    far = UserSession(user="eric", tty="aaa111", tty_name="laptop", repo="far")
    other = UserSession(user="eric", tty="bbb222", tty_name="laptop", repo="other")

    assert SessionAddress([far, other], "near").find("eric", "laptop") is far
