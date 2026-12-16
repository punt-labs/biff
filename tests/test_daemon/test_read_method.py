"""The ``read`` method: a batch fitted to its budget, acknowledged once delivered."""

from __future__ import annotations

from biff.daemon.operations.read_method import READ_BUDGET_BYTES, Outcome, ReadMethod
from biff.wire.frame_base import MAX_FRAME_BYTES


def test_the_default_budget_leaves_half_the_frame_for_its_own_fields() -> None:
    assert READ_BUDGET_BYTES == MAX_FRAME_BYTES // 2


def test_an_outcome_without_an_acknowledgement_has_none_to_run() -> None:
    assert Outcome({"data": []}).acknowledge is None


def test_a_read_method_keeps_the_budget_it_was_given() -> None:
    assert ReadMethod(700)._budget == 700
