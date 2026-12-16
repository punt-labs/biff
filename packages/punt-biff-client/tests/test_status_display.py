"""StatusDisplay reaches the status file and the voice only through its ports."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from biff.client.display_queue import DisplayQueue
from biff.client.status_display import StatusDisplay
from biff.client.unread_status import UnreadStatus
from biff.server.arrivals_snapshot import ArrivalsSnapshot
from biff.wire.models import BiffConfig, UnreadSummary, WallPost
from tests._arrivals import QUIET_ARRIVALS


def _arrivals(*, unread: int, user: str, plan: str, mesg: bool) -> ArrivalsSnapshot:
    return ArrivalsSnapshot.of(
        {**QUIET_ARRIVALS, "unread": unread, "user": user, "plan": plan, "mesg": mesg}
    )


@dataclass
class _FileWrites:
    """A status-file port that records what it was asked to write."""

    calls: list[tuple[Path, UnreadStatus]]

    def __call__(self, path: Path, status: UnreadStatus) -> None:
        self.calls.append((path, status))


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
        _arrivals(unread=3, user="gh-login", plan="ship it", mesg=False),
        "tty7",
    )

    [(path, status)] = writes.calls
    assert (path, status.summary.count) == (Path("unread.json"), 3)
    # The user is the one biffd named the session as, not this process's own
    # resolution ("kai"): the status line shows the name teammates address.
    assert status == UnreadStatus(
        UnreadSummary(count=3),
        repo_name="r",
        user="gh-login",
        tty_name="tty7",
        biff_enabled=False,
        display_items=(),
        plan="ship it",
    )


def test_write_does_nothing_for_a_session_without_a_status_file() -> None:
    writes = _FileWrites([])

    StatusDisplay(writes, _Spoken([])).write(
        _subject(None),
        _arrivals(unread=1, user="kai", plan="", mesg=True),
        "tty1",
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
