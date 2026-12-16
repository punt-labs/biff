"""The key a session record is kept under, and what its role says."""

from __future__ import annotations

from biff.daemon.domain.session_key import SessionKey
from biff.wire.session_id import CLI_ROLE


def test_an_agent_key_is_not_a_cli_key() -> None:
    key = SessionKey.for_agent("s-1")

    assert (key.session_id, key.is_cli) == ("s-1", False)


def test_a_cli_role_key_is_a_cli_key() -> None:
    assert SessionKey("s-1", CLI_ROLE).is_cli


def test_the_same_id_under_two_roles_is_two_keys() -> None:
    assert SessionKey.for_agent("s-1") != SessionKey("s-1", CLI_ROLE)
