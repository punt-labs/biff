"""Speak a wall post through vox."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from biff.formatting import sanitized_sender, terminal_safe
from biff.integration import vox

if TYPE_CHECKING:
    from biff.models import WallPost

__all__ = ["VoxWallVoice"]


@final
class VoxWallVoice:
    """The wall voice of a machine that may have vox on it."""

    __slots__ = ()

    def speak(self, wall: WallPost) -> None:
        """Voice *wall* through vox (a no-op if vox is absent)."""
        spoken = terminal_safe(wall.text)
        # from_user has no max_length on the wire; sanitized_sender bounds it
        # before it reaches subprocess argv.
        vox.speak_fire_and_forget(
            f"Wall from {sanitized_sender(wall.from_user)}: {spoken}",
            vibe_tags=vox.vibes_from_text(spoken),
        )

    async def drain(self) -> None:
        """Join the vox children, so asyncio's child watcher lets go of every PID.

        Otherwise SIGCHLD runs ``_do_waitpid`` on a closed loop and logs errors.
        """
        await vox.drain_background_tasks()
