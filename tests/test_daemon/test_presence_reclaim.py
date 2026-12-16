"""A session biffd registers again reclaims the tty name it last held.

The session key is ``{user}:{routing_id}`` and stays the same across a resume;
the display name ``ttyN`` comes back through the hint biffd saves on every
registration.  Registration here is ``PresenceRow.ensure``, biffd's own path.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from biff.daemon.domain.session_address import SessionAddress
from biff.daemon.operations.presence import PresenceRow
from biff.relay import LocalRelay
from biff.wire.models import BiffConfig, Message, UserSession
from biff.wire.session_routing import SessionRouting

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

_CONFIG = BiffConfig(user="kai", repo_name="_test-resume")
_ROUTING = SessionRouting("2f5a1c3e-1b2d-4e5f-8a9b-0c1d2e3f4a5b")
_SID = _ROUTING.routing_id
_KEY = _ROUTING.session_key("kai")


async def _register(relay: LocalRelay) -> str:
    """Register the session as biffd does; return the tty name it holds."""
    return (await PresenceRow(relay, _CONFIG, _ROUTING, "/").ensure()).tty_name


async def test_resume_reclaims_prior_tty_over_lowest_free(tmp_path: Path) -> None:
    relay = LocalRelay(tmp_path)
    await relay.set_session_tty_hint("kai", _SID, "tty5")

    assert await _register(relay) == "tty5"


async def test_resume_keeps_a_saved_alias_shaped_like_a_cli_session_id(
    tmp_path: Path,
) -> None:
    relay = LocalRelay(tmp_path)
    await relay.set_session_tty_hint("kai", _SID, "cli-0123456789abcdef")

    assert await _register(relay) == "cli-0123456789abcdef"


async def test_resume_reclaims_alias_still_held_by_same_session(
    tmp_path: Path,
) -> None:
    """The session's own unreleased reservation is not a foreign collision."""
    relay = LocalRelay(tmp_path)
    assert await relay.reserve_tty_name("kai", "tty16", _KEY)
    await relay.set_session_tty_hint("kai", _SID, "tty16")

    assert await _register(relay) == "tty16"


async def test_resume_falls_back_when_prior_tty_taken(tmp_path: Path) -> None:
    """A live holder of the old name keeps it; this session takes lowest-free."""
    relay = LocalRelay(tmp_path)
    await relay.set_session_tty_hint("kai", _SID, "tty1")
    assert await relay.reserve_tty_name("kai", "tty1", "kai:other-session-id")

    assert await _register(relay) == "tty2"


async def test_poisoned_reclaim_hint_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A team-writable hint naming a dotted segment never reaches the claim."""
    relay = LocalRelay(tmp_path)

    async def _poison(_user: str, _session_id: str) -> str:
        return "evil.name"

    monkeypatch.setattr(relay, "get_session_tty_hint", _poison)

    assert await _register(relay) == "tty1"
    assert "evil.name" not in await relay.list_reserved_names("kai")


async def test_reclaim_success_is_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    relay = LocalRelay(tmp_path)
    await relay.set_session_tty_hint("kai", _SID, "tty5")

    with caplog.at_level(
        logging.INFO, logger="biff.daemon.operations.session_registry"
    ):
        name = await _register(relay)

    assert name == "tty5"
    assert any(
        f"reclaimed prior alias {name} on resume" in r.message
        and r.levelno == logging.INFO
        for r in caplog.records
    )


async def test_reclaim_fallback_is_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    relay = LocalRelay(tmp_path)
    await relay.set_session_tty_hint("kai", _SID, "tty1")
    assert await relay.reserve_tty_name("kai", "tty1", "kai:other-session-id")

    with caplog.at_level(
        logging.INFO, logger="biff.daemon.operations.session_registry"
    ):
        name = await _register(relay)

    assert name == "tty2"
    assert any(
        "prior alias tty1 taken on resume; reassigned tty2" in r.message
        and r.levelno == logging.INFO
        for r in caplog.records
    )


async def test_resume_same_session_id_drains_own_inbox(tmp_path: Path) -> None:
    """Mail sent before the row expired is read after the session returns."""
    relay = LocalRelay(tmp_path)
    first_name = await _register(relay)
    await relay.deliver(Message(from_user="eric", to_user=_KEY, body="hi"))
    # The row and its reservation expire while no one is attached.
    await relay.delete_session(_KEY)
    await relay.release_tty_name("kai", first_name)

    assert await _register(relay) == first_name
    assert [m.body for m in await relay.fetch(_KEY)] == ["hi"]


async def test_recycled_tty_n_never_delivers_to_stale_inbox(tmp_path: Path) -> None:
    """A recycled ttyN resolves to its current holder, not the old inbox."""
    relay = LocalRelay(tmp_path)
    old_sid = "aaaaaaaa-0000-0000-0000-000000000000"
    new_sid = "bbbbbbbb-1111-1111-1111-111111111111"
    await relay.deliver(Message(from_user="eric", to_user=f"kai:{old_sid}", body="old"))
    new_session = UserSession(
        user="kai", tty=new_sid, tty_name="tty1", repo="_test-resume"
    )

    resolved = SessionAddress([new_session]).find("kai", "tty1")

    assert resolved is not None
    assert resolved.tty == new_sid
    assert await relay.fetch(f"kai:{new_sid}") == []
    assert [m.body for m in await relay.fetch(f"kai:{old_sid}")] == ["old"]
