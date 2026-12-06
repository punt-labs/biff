"""Display user idle time independently of heartbeat liveness.

Heartbeat updates last_active on every tick, while tool invocations update
last_tool_at. Exercise the formatters used by who and finger so an inactive
but live session shows its real idle time.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from biff.formatting import WHO_SPECS, format_finger, format_who
from biff.models import BiffConfig, UserSession
from biff.session_registry import register_session
from tests._state import create_state

if TYPE_CHECKING:
    from pathlib import Path

    from biff.server.state import ServerState

_TEST_REPO = "_test-activity-timestamp"


def _finger_idle_value(rendered: str) -> str:
    """Return the exact ``idle`` field value from a ``format_finger`` block.

    A plain substring check (``"idle 0:10" in rendered``) would still pass
    if the format grew a seconds component (``idle 0:10:47``) or rendered a
    malformed value (``idle 0:100``) that merely starts with the expected
    text -- this isolates the whole field so the comparison is exact.
    """
    on_since_line = next(
        line for line in rendered.splitlines() if line.strip().startswith("On since")
    )
    return on_since_line.rsplit("idle ", 1)[1]


def _who_idle_cell(rendered: str) -> str:
    """Return the IDLE column value from a single-row /who table.

    Whitespace-splitting the row would silently misalign as soon as any
    cell contains internal whitespace of its own (a longer hostname, a
    multi-word alias) -- every WHO_SPECS column happens to be a single
    token today, so it would pass by luck rather than by correctness.
    Instead, slice both lines at the exact character offsets where the
    IDLE column starts and where the next column starts, read off the
    header's own rendered layout using the real WHO_SPECS column order.
    ``HEADER_PREFIX``/``ROW_PREFIX`` are asserted equal width by
    ``_formatting.py``, so the header's offsets apply unchanged to the
    row.
    """
    header, row = rendered.splitlines()[:2]
    names = [spec.header for spec in WHO_SPECS]
    idle_pos = names.index("IDLE")
    start = header.index("IDLE")
    end = header.index(names[idle_pos + 1], start)
    return row[start:end].strip()


async def _registered(state: ServerState) -> UserSession:
    """Register *state*'s session as a login does; return the new row."""
    session, _ = await register_session(
        state.relay,
        state.config.user,
        state.tty,
        display_name=state.config.display_name,
        kind=state.config.kind,
        hostname="test-host",
        pwd="/test",
        repo=_TEST_REPO,
    )
    return session


class TestIdleDisplaySurvivesHeartbeat:
    """Heartbeat ticks alone must not advance the displayed idle time."""

    async def test_finger_idle_reflects_real_inactivity_not_heartbeat(
        self, tmp_path: Path
    ) -> None:
        config = BiffConfig(user="kai", repo_name=_TEST_REPO)
        state = create_state(config, tmp_path, tty="a1b2c3d4")
        await _registered(state)

        session = await state.relay.get_session(state.session_key)
        assert session is not None
        backdated = datetime.now(UTC) - timedelta(minutes=10)
        await state.relay.update_session(
            session.model_copy(
                update={"last_active": backdated, "last_tool_at": backdated}
            )
        )

        # The background heartbeat loop's only job: several ticks, no real
        # tool calls in between.
        for _ in range(3):
            await state.relay.heartbeat(state.session_key)

        session = await state.relay.get_session(state.session_key)
        assert session is not None
        rendered = format_finger(session)
        assert _finger_idle_value(rendered) == "0:10", (
            f"heartbeat ticks advanced the displayed idle time: {rendered!r}"
        )

    async def test_who_idle_reflects_real_inactivity_not_heartbeat(
        self, tmp_path: Path
    ) -> None:
        # kind left blank on purpose: the K column then renders empty,
        # proving _who_idle_cell's column-boundary slicing handles a
        # blank cell correctly (a whitespace .split() would not have).
        config = BiffConfig(user="kai", repo_name=_TEST_REPO)
        state = create_state(config, tmp_path, tty="a1b2c3d4")
        await _registered(state)

        session = await state.relay.get_session(state.session_key)
        assert session is not None
        backdated = datetime.now(UTC) - timedelta(minutes=10)
        await state.relay.update_session(
            session.model_copy(
                update={"last_active": backdated, "last_tool_at": backdated}
            )
        )

        for _ in range(3):
            await state.relay.heartbeat(state.session_key)

        sessions = await state.relay.get_sessions()
        rendered = format_who(sessions)
        idle_cell = _who_idle_cell(rendered)
        assert idle_cell == "10m", (
            f"heartbeat ticks advanced the displayed idle time: {rendered!r}"
        )


class TestRegistrationSetsLastToolAt:
    """A freshly registered session idles from its own start time."""

    async def test_register_session_sets_last_tool_at(self, tmp_path: Path) -> None:
        state = create_state(
            BiffConfig(user="kai", repo_name=_TEST_REPO), tmp_path, tty="a1b2c3d4"
        )
        session = await _registered(state)
        assert session.last_tool_at == session.last_active
