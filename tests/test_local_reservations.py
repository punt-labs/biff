"""Tty name reservations and reclaim hints of a local relay."""

from __future__ import annotations

from pathlib import Path

import pytest

from biff.relay import LocalRelay


@pytest.fixture
def relay(tmp_path: Path) -> LocalRelay:
    return LocalRelay(data_dir=tmp_path)


async def test_a_free_name_is_reserved_once(relay: LocalRelay) -> None:
    assert await relay.reserve_tty_name("kai", "tty1", "kai:ab12") is True
    assert await relay.reserve_tty_name("kai", "tty1", "kai:cd34") is False


async def test_the_owner_of_a_name_is_the_session_that_reserved_it(
    relay: LocalRelay,
) -> None:
    await relay.reserve_tty_name("kai", "tty1", "kai:ab12")
    assert await relay.get_tty_reservation_owner("kai", "tty1") == "kai:ab12"


async def test_a_released_name_can_be_reserved_again(relay: LocalRelay) -> None:
    await relay.reserve_tty_name("kai", "tty1", "kai:ab12")
    await relay.release_tty_name("kai", "tty1")
    assert await relay.reserve_tty_name("kai", "tty1", "kai:cd34") is True


async def test_a_name_is_released_only_by_its_owner(relay: LocalRelay) -> None:
    await relay.reserve_tty_name("kai", "tty1", "kai:ab12")
    assert await relay.release_tty_name_if("kai", "tty1", "kai:cd34") is False
    assert await relay.release_tty_name_if("kai", "tty1", "kai:ab12") is True


async def test_the_reserved_names_of_a_user_are_listed(relay: LocalRelay) -> None:
    await relay.reserve_tty_name("kai", "tty1", "kai:ab12")
    await relay.reserve_tty_name("eric", "tty2", "eric:cd34")
    assert await relay.list_reserved_names("kai") == ["tty1"]


async def test_a_hint_is_read_back_for_its_session_id(relay: LocalRelay) -> None:
    await relay.set_session_tty_hint("kai", "2f5a1c3e-1b2d", "tty3")
    assert await relay.get_session_tty_hint("kai", "2f5a1c3e-1b2d") == "tty3"
