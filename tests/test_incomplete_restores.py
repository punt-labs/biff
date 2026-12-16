"""Tests for the record of restores a rollback could not complete."""

from __future__ import annotations

from biff.harness.incomplete_restores import IncompleteRestores


class TestIncompleteRestores:
    def test_an_empty_record_is_falsy(self) -> None:
        assert not IncompleteRestores()

    def test_a_note_makes_the_record_truthy(self) -> None:
        assert IncompleteRestores().plus("a.json: busy")

    def test_an_empty_note_leaves_the_record_unchanged(self) -> None:
        record = IncompleteRestores(("a.json: busy",))
        assert record.plus("") is record

    def test_the_summary_names_every_entry_in_order(self) -> None:
        record = IncompleteRestores().plus("a.json: busy").plus("b.md: gone")
        assert record.summary() == "rollback incomplete: a.json: busy; b.md: gone"
