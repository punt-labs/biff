"""Tests for the in-memory role table."""

from __future__ import annotations

from biff.daemon.domain.role_source import RoleTable
from biff.wire.role_entry import RoleEntry


class TestRoleTable:
    def test_a_handle_in_the_table_holds_its_roles(self) -> None:
        coo = RoleEntry("coo", "engineering")
        assert RoleTable({"claude": (coo,)}).roles_of("claude") == (coo,)

    def test_a_handle_not_in_the_table_holds_no_roles(self) -> None:
        coo = RoleEntry("coo", "engineering")
        assert RoleTable({"claude": (coo,)}).roles_of("kai") == ()

    def test_the_empty_table_gives_no_handle_a_role(self) -> None:
        assert RoleTable.empty().roles_of("claude") == ()
