"""StatusDisplay reaches the status file and the voice only through its ports."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from biff.models import BiffConfig, UnreadSummary, WallPost
from biff.server.display_queue import DisplayQueue
from biff.server.status_display import StatusDisplay

if TYPE_CHECKING:
    from biff.server.display_queue import DisplayItem


@dataclass
class _FileWrites:
    """A status-file port that records what it was asked to write."""

    calls: list[tuple[Path, UnreadSummary, dict[str, object]]]

    def __call__(
        self,
        path: Path,
        summary: UnreadSummary,
        *,
        repo_name: str,
        user: str,
        tty_name: str,
        biff_enabled: bool,
        display_items: list[DisplayItem] | None = None,
        plan: str = "",
    ) -> None:
        self.calls.append(
            (
                path,
                summary,
                {
                    "repo_name": repo_name,
                    "user": user,
                    "tty_name": tty_name,
                    "biff_enabled": biff_enabled,
                    "display_items": display_items,
                    "plan": plan,
                },
            )
        )


@dataclass
class _Spoken:
    """A wall-voice port that records the walls it was asked to speak."""

    walls: list[WallPost]

    def speak(self, wall: WallPost) -> None:
        self.walls.append(wall)

    async def drain(self) -> None:
        return


@dataclass(frozen=True)
class _Subject:
    """The three things a status display reads of a server state."""

    unread_path: Path | None
    display_queue: DisplayQueue
    config: BiffConfig


def _subject(unread_path: Path | None) -> _Subject:
    return _Subject(unread_path, DisplayQueue(), BiffConfig(user="kai", repo_name="r"))


def test_write_hands_the_file_port_the_subject_identity_and_queue() -> None:
    writes = _FileWrites([])
    display = StatusDisplay(writes, _Spoken([]))

    display.write(
        _subject(Path("unread.json")),
        UnreadSummary(count=3),
        biff_enabled=False,
        plan="ship it",
        tty_name="tty7",
    )

    [(path, summary, fields)] = writes.calls
    assert (path, summary.count) == (Path("unread.json"), 3)
    assert fields == {
        "repo_name": "r",
        "user": "kai",
        "tty_name": "tty7",
        "biff_enabled": False,
        "display_items": [],
        "plan": "ship it",
    }


def test_write_does_nothing_for_a_session_without_a_status_file() -> None:
    writes = _FileWrites([])

    StatusDisplay(writes, _Spoken([])).write(
        _subject(None),
        UnreadSummary(count=1),
        biff_enabled=True,
        plan="",
        tty_name="tty1",
    )

    assert writes.calls == []


def _wall(text: str, *, hours: float = 1, posted_minutes_ago: int = 0) -> WallPost:
    now = datetime.now(UTC)
    return WallPost(
        text=text,
        from_user="eric",
        posted_at=now - timedelta(minutes=posted_minutes_ago),
        expires_at=now + timedelta(hours=hours),
    )


def test_announce_hands_a_new_wall_to_the_voice_port() -> None:
    spoken = _Spoken([])
    wall = _wall("freeze")

    StatusDisplay(_FileWrites([]), spoken).announce(wall)

    assert spoken.walls == [wall]


def test_announce_does_not_repeat_a_wall_it_has_voiced() -> None:
    spoken = _Spoken([])
    display = StatusDisplay(_FileWrites([]), spoken)
    wall = _wall("freeze")

    display.announce(wall)
    display.announce(wall)

    assert spoken.walls == [wall]


def test_announce_voices_a_wall_posted_again_with_the_same_text() -> None:
    spoken = _Spoken([])
    display = StatusDisplay(_FileWrites([]), spoken)
    first = _wall("freeze", posted_minutes_ago=5)
    second = _wall("freeze")

    display.announce(first)
    display.announce(second)

    assert spoken.walls == [first, second]


def test_announce_none_forgets_the_wall_so_it_is_voiced_again() -> None:
    spoken = _Spoken([])
    display = StatusDisplay(_FileWrites([]), spoken)
    wall = _wall("freeze")

    display.announce(wall)
    display.announce(None)
    display.announce(wall)

    assert spoken.walls == [wall, wall]


def test_announce_does_not_voice_an_expired_wall() -> None:
    spoken = _Spoken([])

    StatusDisplay(_FileWrites([]), spoken).announce(
        _wall("freeze", hours=-1, posted_minutes_ago=120)
    )

    assert spoken.walls == []
