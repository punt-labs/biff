"""Tests for the in-memory key table."""

from __future__ import annotations

from biff.daemon.domain.key_source import KeyTable
from biff.wire.models import UserSession


async def test_a_listed_user_in_the_table_gets_its_key() -> None:
    table = KeyTable({"jim": "npub1a", "kai": "npub1b"})
    found = await table.lookup([UserSession(user="jim", tty="a")])
    assert found == {"jim": "npub1a"}


async def test_a_user_twice_in_the_list_is_found_once() -> None:
    table = KeyTable({"jim": "npub1a"})
    sessions = [UserSession(user="jim", tty="a"), UserSession(user="jim", tty="b")]
    assert await table.lookup(sessions) == {"jim": "npub1a"}


async def test_a_user_not_in_the_table_is_left_out() -> None:
    table = KeyTable({"jim": "npub1a"})
    assert await table.lookup([UserSession(user="kai", tty="a")]) == {}


async def test_the_empty_table_finds_no_key() -> None:
    found = await KeyTable.empty().lookup([UserSession(user="jim", tty="a")])
    assert found == {}
