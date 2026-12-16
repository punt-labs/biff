"""Integration tests for /wall tool via RecordingClient.

Tests wall post, read, clear, expiry, and replace-on-post behavior
using the LocalRelay (filesystem-backed, in-memory transport).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from biff.testing import RecordingClient
from biff.wire._formatting import TABLE_WIDTH, visible_width
from biff.wire.atomic_file import AtomicFile
from biff.wire.models import WallPost


class TestWallPostAndRead:
    async def test_post_wall(self, kai: RecordingClient) -> None:
        result = await kai.call("wall", message="release freeze")
        assert "Wall posted" in result
        assert "release freeze" in result

    async def test_read_wall(self, kai: RecordingClient) -> None:
        await kai.call("wall", message="deploy in progress")
        result = await kai.call("wall")
        assert "deploy in progress" in result
        assert "WALL" in result

    async def test_no_active_wall(self, kai: RecordingClient) -> None:
        result = await kai.call("wall")
        assert "No active wall" in result

    async def test_post_with_duration(self, kai: RecordingClient) -> None:
        result = await kai.call("wall", message="sprint freeze", duration="2h")
        assert "Wall posted" in result
        assert "sprint freeze" in result

    async def test_post_confirmation_wraps_cjk_within_the_table_width(
        self, kai: RecordingClient
    ) -> None:
        """The MCP post confirmation must wrap a CJK-heavy message."""

        cjk_message = "这是一段很长的中文文本用来测试自动换行是否正常工作" * 3
        result = await kai.call("wall", message=cjk_message)
        lines = result.splitlines()
        assert len(lines) > 2  # lead + wrapped body lines
        for line in lines:
            assert visible_width(line) <= TABLE_WIDTH


class TestWallClear:
    async def test_clear_wall(self, kai: RecordingClient) -> None:
        await kai.call("wall", message="temp wall")
        result = await kai.call("wall", clear=True)
        assert "cleared" in result.lower()

        # Verify it's gone
        result = await kai.call("wall")
        assert "No active wall" in result

    async def test_clear_when_no_wall(self, kai: RecordingClient) -> None:
        result = await kai.call("wall", clear=True)
        assert "cleared" in result.lower()


class TestWallReplace:
    async def test_new_replaces_old(self, kai: RecordingClient) -> None:
        await kai.call("wall", message="first wall")
        await kai.call("wall", message="second wall")
        result = await kai.call("wall")
        assert "second wall" in result
        assert "first wall" not in result


class TestWallSenderTty:
    async def test_wall_includes_sender_tty(self, kai: RecordingClient) -> None:
        """Wall output includes the sender's tty name."""
        await kai.call("tty", name="main")
        await kai.call("wall", message="deploy freeze")
        result = await kai.call("wall")
        assert "kai (main)" in result
        assert "@kai" not in result

    async def test_wall_with_auto_assigned_tty(self, kai: RecordingClient) -> None:
        """Wall output includes auto-assigned tty (server always auto-assigns)."""
        await kai.call("wall", message="no explicit tty")
        result = await kai.call("wall")
        assert "kai (tty1)" in result
        assert "@kai" not in result


class TestWallCrossUser:
    async def test_wall_visible_to_other_user(
        self, kai: RecordingClient, eric: RecordingClient
    ) -> None:
        """Wall posted by kai should be visible to eric."""
        await kai.call("wall", message="team standup in 5")
        result = await eric.call("wall")
        assert "team standup in 5" in result

    async def test_eric_clears_kai_wall(
        self, kai: RecordingClient, eric: RecordingClient
    ) -> None:
        """Any team member can clear the wall."""
        await kai.call("wall", message="temp announcement")
        await eric.call("wall", clear=True)
        result = await kai.call("wall")
        assert "No active wall" in result


class TestWallExpiry:
    async def test_expired_wall_not_returned(
        self, shared_data_dir: object, kai: RecordingClient
    ) -> None:
        """Manually create an expired wall and verify it's not returned."""

        data_dir = Path(str(shared_data_dir))
        now = datetime.now(UTC)
        expired = WallPost(
            text="old wall",
            from_user="kai",
            posted_at=now - timedelta(hours=2),
            expires_at=now - timedelta(hours=1),
        )
        data_dir.mkdir(parents=True, exist_ok=True)
        AtomicFile(data_dir / "wall.json").write(expired.model_dump_json() + "\n")

        result = await kai.call("wall")
        assert "No active wall" in result


class TestWallDurationValidation:
    async def test_invalid_duration(self, kai: RecordingClient) -> None:
        result = await kai.call("wall", message="test", duration="abc")
        assert "Unrecognized" in result

    async def test_exceeds_max_duration(self, kai: RecordingClient) -> None:
        result = await kai.call("wall", message="test", duration="10d")
        assert "maximum" in result

    async def test_long_message_truncated(self, kai: RecordingClient) -> None:
        result = await kai.call("wall", message="x" * 250)
        assert "Wall posted" in result

    async def test_whitespace_only_message_treated_as_read(
        self, kai: RecordingClient
    ) -> None:
        """Whitespace-only message should fall through to read mode, not error."""
        result = await kai.call("wall", message="   ")
        assert "No active wall" in result


class TestWallVoxIntegration:
    """Vox speak fires on new wall (L1 integration)."""

    async def test_speak_called_on_new_wall(self, kai: RecordingClient) -> None:
        with (
            patch(
                "biff.commands.integration.vox.vox_binary",
                return_value="/usr/local/bin/vox",
            ),
            patch("biff.commands.integration.vox.speak_fire_and_forget") as mock_speak,
        ):
            await kai.call("wall", message="deploy freeze")
            mock_speak.assert_called_once()
            text = mock_speak.call_args[0][0]
            assert "deploy freeze" in text
            assert "Wall from" in text

    async def test_speak_not_called_on_clear(self, kai: RecordingClient) -> None:
        await kai.call("wall", message="temp")
        with patch("biff.commands.integration.vox.speak_fire_and_forget") as mock_speak:
            await kai.call("wall", clear=True)
            mock_speak.assert_not_called()

    async def test_vibes_from_emoticon(self, kai: RecordingClient) -> None:
        with (
            patch(
                "biff.commands.integration.vox.vox_binary",
                return_value="/usr/local/bin/vox",
            ),
            patch("biff.commands.integration.vox.speak_fire_and_forget") as mock_speak,
        ):
            await kai.call("wall", message="shipped :D")
            vibes = mock_speak.call_args[1]["vibe_tags"]
            assert "excited" in vibes

    async def test_no_vox_is_silent(self, kai: RecordingClient) -> None:
        with (
            patch(
                "biff.commands.integration.vox.vox_binary",
                return_value=None,
            ),
            patch("biff.commands.integration.vox.speak_fire_and_forget") as mock_speak,
        ):
            await kai.call("wall", message="no vox here")
            # speak_fire_and_forget is still called — it checks
            # vox_binary internally and no-ops. But the wiring fires.
            mock_speak.assert_called_once()
