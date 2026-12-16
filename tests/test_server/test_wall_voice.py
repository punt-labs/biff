"""A wall post is spoken through the vox port the voice is given."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from biff.commands.integration.wall_voice import VoxWallVoice
from biff.wire.models import WallPost


class _FakeVox:
    def __init__(self) -> None:
        self.spoken: list[tuple[str, str]] = []
        self.drained = 0

    def speak_fire_and_forget(self, text: str, *, vibe_tags: str = "") -> None:
        self.spoken.append((text, vibe_tags))

    def vibes_from_text(self, text: str) -> str:
        return f"[{len(text)}]"

    async def drain_background_tasks(self) -> None:
        self.drained += 1


def _wall(text: str, sender: str = "kai") -> WallPost:
    now = datetime.now(UTC)
    return WallPost(
        text=text, from_user=sender, posted_at=now, expires_at=now + timedelta(hours=1)
    )


def test_speak_names_the_sender_and_passes_the_text_with_its_vibes() -> None:
    vox = _FakeVox()

    VoxWallVoice(vox).speak(_wall("deploy freeze"))

    assert vox.spoken == [("Wall from kai: deploy freeze", "[13]")]


@pytest.mark.asyncio
async def test_drain_joins_the_vox_children() -> None:
    vox = _FakeVox()

    await VoxWallVoice(vox).drain()

    assert vox.drained == 1
