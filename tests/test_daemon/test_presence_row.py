"""A presence row biffd rebuilds after expiry never shares a tty name.

The row and its tty reservation can both expire while no one is attached.
Another session may claim the old name meanwhile; the rebuilt row must then
take a new name and hold the reservation for whatever name it shows.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from biff.daemon.operations.presence import PresenceRow
from biff.relay import LocalRelay
from biff.wire.models import BiffConfig
from biff.wire.session_routing import SessionRouting
from biff.wire.tty import claim_tty_name

if TYPE_CHECKING:
    from pathlib import Path

_CONFIG = BiffConfig(user="kai", repo_name="_test-presence-row")
_GONE = SessionRouting("11111111-1111-4111-8111-111111111111")
_NEWCOMER = SessionRouting("22222222-2222-4222-8222-222222222222")


async def _expire(relay: LocalRelay, presence: PresenceRow, name: str) -> None:
    """Drop the row and its reservation, as the relay's own expiry does."""
    await relay.delete_session(presence.key)
    await relay.release_tty_name("kai", name)


async def test_a_name_taken_meanwhile_is_not_reused(tmp_path: Path) -> None:
    relay = LocalRelay(tmp_path)
    presence = PresenceRow(relay, _CONFIG, _GONE, "/work")
    assert (await presence.ensure()).tty_name == "tty1"
    await _expire(relay, presence, "tty1")
    newcomer = _NEWCOMER.session_key("kai")
    assert await claim_tty_name(relay, "kai", newcomer) == "tty1"

    revived = await presence.ensure()

    assert revived.tty_name == "tty2"
    owners = [
        await relay.get_tty_reservation_owner("kai", name) for name in ("tty1", "tty2")
    ]
    assert owners == [newcomer, presence.key]
    assert await relay.get_session_tty_hint("kai", _GONE.routing_id) == "tty2"


async def test_a_free_name_is_reserved_again(tmp_path: Path) -> None:
    relay = LocalRelay(tmp_path)
    presence = PresenceRow(relay, _CONFIG, _GONE, "/work")
    assert (await presence.ensure()).tty_name == "tty1"
    await _expire(relay, presence, "tty1")

    revived = await presence.ensure()

    assert revived.tty_name == "tty1"
    assert await relay.get_tty_reservation_owner("kai", "tty1") == presence.key
