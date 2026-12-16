"""Speak a wall post through vox."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, Self, final

from biff.wire._formatting import terminal_safe
from biff.wire.formatting import sanitized_sender

if TYPE_CHECKING:
    from biff.wire.models import WallPost

__all__ = ["VoxWallVoice"]


class _Vox(Protocol):
    """The vox integration, as the wall voice drives it."""

    def speak_fire_and_forget(self, text: str, *, vibe_tags: str = "") -> None:
        """Speak *text* in the background, a no-op if vox is absent."""
        ...

    def vibes_from_text(self, text: str) -> str:
        """Return the vibe tags of the first emoticon in *text*."""
        ...

    async def drain_background_tasks(self) -> None:
        """Join the vox children that are still running."""
        ...


@final
class VoxWallVoice:
    """The wall voice of a machine that may have vox on it."""

    __slots__ = ("_vox",)

    _vox: _Vox

    def __new__(cls, vox: _Vox) -> Self:
        """Speak through *vox*, the vox integration module."""
        self = super().__new__(cls)
        self._vox = vox
        return self

    def speak(self, wall: WallPost) -> None:
        """Voice *wall* through vox (a no-op if vox is absent)."""
        spoken = terminal_safe(wall.text)
        # from_user has no max_length on the wire; sanitized_sender bounds it
        # before it reaches subprocess argv.
        self._vox.speak_fire_and_forget(
            f"Wall from {sanitized_sender(wall.from_user)}: {spoken}",
            vibe_tags=self._vox.vibes_from_text(spoken),
        )

    async def drain(self) -> None:
        """Join the vox children, so asyncio's child watcher lets go of every PID.

        Otherwise SIGCHLD runs ``_do_waitpid`` on a closed loop and logs errors.
        """
        await self._vox.drain_background_tasks()
