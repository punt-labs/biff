"""A posted wall is shown with its sender, made safe, and with its time left."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from biff.server.wall_description import WallDescription
from biff.wire.models import WallPost


def _wall(text: str, *, tty: str = "tty2") -> WallPost:
    return WallPost(
        text=text,
        from_user="eric",
        from_tty=tty,
        expires_at=datetime.now(UTC) + timedelta(minutes=30),
    )


def test_the_status_line_names_the_sender_and_strips_escapes() -> None:
    line = WallDescription(_wall("deploy \x1b[31mnow")).line
    assert line.startswith('"eric (tty2)": ')
    assert "deploy" in line
    assert "\x1b" not in line


def test_the_description_carries_the_wall_and_how_to_clear_it() -> None:
    description = WallDescription(_wall("freeze at noon")).description
    assert description.startswith('[WALL] "freeze at noon" — "eric (tty2)", ')
    assert "expires in" in description
    assert description.endswith("Use wall(clear=True) to remove.")
