"""The status line's file and the spoken wall, through ports the caller supplies."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Protocol, Self, final

from biff.models import UnreadSummary

if TYPE_CHECKING:
    from biff.models import BiffConfig, WallPost
    from biff.server.display_queue import DisplayItem, DisplayQueue

__all__ = ["StatusDisplay", "StatusFileWriter", "StatusSubject", "WallVoice"]


class _Arrivals(Protocol):
    """What biffd's ``arrivals`` reply says that the status file shows."""

    @property
    def unread(self) -> int:
        """Unread mail."""
        ...

    @property
    def user(self) -> str:
        """The user biffd named the session as."""
        ...

    @property
    def mesg_on(self) -> bool:
        """Whether the session takes messages."""
        ...

    @property
    def plan(self) -> str:
        """The session's plan."""
        ...


class StatusFileWriter(Protocol):
    """Writes the unread status file the status bar reads."""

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
        """Write the file at *path* from *summary* and the rotation *display_items*."""
        ...


class WallVoice(Protocol):
    """Speaks a wall post aloud."""

    def speak(self, wall: WallPost) -> None:
        """Voice *wall*; a no-op where there is nothing to speak with."""
        ...

    async def drain(self) -> None:
        """Stop speech in flight and reap its processes before the loop closes."""
        ...


class StatusSubject(Protocol):
    """What :class:`StatusDisplay` reads of a server's state to write its file."""

    @property
    def unread_path(self) -> Path | None:
        """The status file of the session, or ``None`` when it has none."""
        ...

    @property
    def display_queue(self) -> DisplayQueue:
        """The queue of walls and talk lines the status bar rotates through."""
        ...

    @property
    def config(self) -> BiffConfig:
        """The identity the file names."""
        ...


@final
class StatusDisplay:
    """The status line's file and the spoken wall, for the CLI and the MCP server.

    Both reach the world through a port given at construction, so this module
    imports neither the status-file writer nor the voice.
    """

    __slots__ = ("_spoken", "_voice", "_write_file")

    _write_file: StatusFileWriter
    _voice: WallVoice
    _spoken: tuple[str, str]

    def __new__(cls, write_file: StatusFileWriter, voice: WallVoice) -> Self:
        """Write files with *write_file* and speak walls with *voice*."""
        self = super().__new__(cls)
        self._write_file = write_file
        self._voice = voice
        self._spoken = ("", "")
        return self

    def write(
        self,
        subject: StatusSubject,
        arrivals: _Arrivals,
        tty_name: str,
    ) -> None:
        """Write *subject*'s status file from biffd's *arrivals* and its queue.

        The user is the one biffd named the session as, which can differ from
        the one this process resolved: the status line shows the name others
        address.  *tty_name* is the name to show, a rename biffd has not yet
        confirmed included.
        """
        if subject.unread_path is None:
            return
        # Rotation is computed here, when the queue is read, not by a timer.
        subject.display_queue.advance_if_due()
        self._write_file(
            subject.unread_path,
            UnreadSummary(count=arrivals.unread),
            repo_name=subject.config.repo_name,
            # An older biffd sends no user: show the identity this process resolved.
            user=arrivals.user or subject.config.user,
            tty_name=tty_name,
            biff_enabled=arrivals.mesg_on,
            display_items=subject.display_queue.snapshot(),
            plan=arrivals.plan,
        )

    def announce(self, wall: WallPost | None) -> None:
        """Voice *wall* if it is new; ``None`` or an expired wall forgets the last.

        A countdown changes a wall's description every tick, so what is new is
        decided by the wall's text and post time, not by its description.
        """
        if wall is None or wall.is_expired:
            self._spoken = ("", "")
            return
        key = (wall.text, wall.posted_at.isoformat())
        if key != self._spoken:
            self._spoken = key
            self._voice.speak(wall)

    async def drain(self) -> None:
        """Stop vox's speech processes and reap them; called once, at shutdown.

        Speech is cut off, not awaited: reaping lets asyncio's child watcher
        release every PID before the event loop closes.
        """
        await self._voice.drain()
