"""A ``StateBlueprint`` holds the checkout's answer fixed or following, not both."""

from __future__ import annotations

import pytest

from biff.wire.models import BiffConfig
from tests._state import create_state


def test_dormant_and_markers_together_are_refused() -> None:
    with pytest.raises(ValueError, match="alternatives"):
        create_state(
            BiffConfig(user="kai", repo_name="r"), dormant=True, markers=lambda: True
        )


def test_markers_alone_make_a_following_checkout() -> None:
    state = create_state(BiffConfig(user="kai", repo_name="r"), markers=lambda: True)

    assert state.checkout.follow_enablement


def test_dormant_alone_makes_a_fixed_checkout() -> None:
    state = create_state(BiffConfig(user="kai", repo_name="r"), dormant=True)

    assert (state.checkout.follow_enablement, state.checkout.off) == (False, True)
