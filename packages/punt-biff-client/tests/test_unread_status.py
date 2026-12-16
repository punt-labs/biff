"""Tests for UnreadStatus: the value the status bar's file is written from."""

from __future__ import annotations

import dataclasses

import pytest

from biff.client.unread_status import UnreadStatus
from biff.wire.models import UnreadSummary


def _status() -> UnreadStatus:
    return UnreadStatus(
        UnreadSummary(count=2),
        repo_name="r",
        user="kai",
        tty_name="tty1",
        biff_enabled=True,
    )


def test_rotation_and_plan_default_to_empty() -> None:
    status = _status()
    assert status.display_items == ()
    assert status.plan == ""


@pytest.mark.parametrize("field", ["user", "repo_name", "tty_name", "plan"])
def test_a_status_cannot_be_changed_after_it_is_built(field: str) -> None:
    status = _status()
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(status, field, "eric")
