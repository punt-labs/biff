"""Tests for the role entry value."""

from __future__ import annotations

from biff.wire.role_entry import RoleEntry


class TestRoleEntry:
    def test_manager_fields_default_to_empty(self) -> None:
        entry = RoleEntry("ceo", "engineering")
        assert entry.manager_role == ""
        assert entry.manager_person == ""

    def test_entries_with_the_same_fields_are_equal(self) -> None:
        assert RoleEntry("coo", "t", "ceo", "jim") == RoleEntry(
            "coo", "t", "ceo", "jim"
        )
