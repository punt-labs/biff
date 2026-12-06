"""``Checkout.off`` follows the enablement markers only when given them."""

from __future__ import annotations

import pytest

from biff.checkout import Checkout


@pytest.mark.parametrize("dormant", [True, False])
def test_without_markers_off_is_dormant(dormant: bool) -> None:
    assert Checkout(dormant=dormant).off is dormant


@pytest.mark.parametrize("enabled", [True, False])
def test_with_markers_off_is_the_opposite_of_enabled(enabled: bool) -> None:
    assert Checkout(markers=lambda: enabled).off is not enabled


def test_markers_override_dormant() -> None:
    assert Checkout(dormant=True, markers=lambda: True).off is False


def test_the_markers_are_read_each_time() -> None:
    enabled = [True]
    checkout = Checkout(markers=lambda: enabled[0])

    first = checkout.off
    enabled[0] = False

    assert (first, checkout.off) == (False, True)


def test_a_server_without_markers_does_not_follow_enablement() -> None:
    assert Checkout().follow_enablement is False


def test_a_server_with_markers_follows_enablement() -> None:
    assert Checkout(markers=lambda: True).follow_enablement is True
