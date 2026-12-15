"""A dormant server opens nothing in biffd: the channel feed follows no session."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from biff.models import BiffConfig
from biff.session_routing import SessionRouting
from tests._state import create_state

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(("dormant", "followed"), [(True, 0), (False, 1)])
def test_only_an_enabled_server_has_its_channel_feed_follow_the_session(
    tmp_path: Path, *, dormant: bool, followed: int
) -> None:
    state = create_state(BiffConfig(user="kai", repo_name="r"), dormant=dormant)
    bound: list[SessionRouting] = []
    object.__setattr__(state, "session_bound", bound.append)

    state.bind(SessionRouting("sess-1"), off=state.checkout.off)

    assert len(bound) == followed
