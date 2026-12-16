"""Tests for ``biff.daemon.operations.status``."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from biff.daemon.operations.cli_context import CliContext
from biff.daemon.operations.status import status
from biff.daemon.operations.wall import wall
from biff.relay import LocalRelay
from biff.wire._formatting import TABLE_WIDTH, visible_width
from biff.wire.models import BiffConfig, Message, UserSession, WallPost


class TestStatus:
    async def test_basic_status(self, ctx: CliContext, tmp_path: Path) -> None:
        result = await status(ctx)
        assert not result.error
        assert "biff" in result.text
        assert "kai" in result.text
        assert f"relay: local ({tmp_path})" in result.text
        assert "connected" not in result.text
        assert "unread: 0" in result.text
        assert "wall: (none)" in result.text
        json_data = result.json_data
        assert isinstance(json_data, dict)
        assert json_data["user"] == "kai"
        assert json_data["relay"] == "local"
        assert json_data["relay_dir"] == str(tmp_path)
        assert json_data["unread"] == 0
        assert json_data["wall"] is None

    async def test_nats_relay_is_named_by_its_url(self, relay: LocalRelay) -> None:
        nats_ctx = CliContext(
            relay=relay,
            config=BiffConfig(user="kai", repo_name="test", relay_url="nats://x:4222"),
            session_key="kai:abc12345",
            user="kai",
            tty="abc12345",
        )
        result = await status(nats_ctx)
        assert "relay: nats://x:4222 (connected)" in result.text
        json_data = result.json_data
        assert isinstance(json_data, dict)
        assert json_data["relay_dir"] is None

    async def test_status_with_no_session_row_names_no_tty(
        self, ctx: CliContext
    ) -> None:
        """No row means no name: a harness session must never be called "cli"."""
        result = await status(ctx)

        json_data = result.json_data
        assert isinstance(json_data, dict)
        assert (json_data["tty_name"], "session: cli" in result.text) == ("", True)

    async def test_status_with_session(
        self, ctx: CliContext, relay: LocalRelay
    ) -> None:
        await relay.update_session(
            UserSession(user="kai", tty="abc12345", tty_name="dev")
        )
        result = await status(ctx)
        assert not result.error
        assert "dev" in result.text
        json_data = result.json_data
        assert isinstance(json_data, dict)
        assert json_data["tty_name"] == "dev"

    async def test_status_with_unread(self, ctx: CliContext, relay: LocalRelay) -> None:

        # Targeted message to the TTY inbox
        await relay.deliver(
            Message(from_user="eric", to_user="kai:abc12345", body="hey"),
            sender_key="eric:def67890",
        )
        result = await status(ctx)
        assert not result.error
        assert "unread:" in result.text
        json_data = result.json_data
        assert isinstance(json_data, dict)
        assert json_data["unread"] >= 1

    @pytest.mark.usefixtures("relay")
    async def test_status_with_active_wall(self, ctx: CliContext) -> None:
        await wall(ctx, "deploy freeze", "1h", clear=False)
        result = await status(ctx)
        assert not result.error
        assert "deploy freeze" in result.text
        assert "wall:" in result.text
        assert "wall: (none)" not in result.text
        json_data = result.json_data
        assert isinstance(json_data, dict)
        assert json_data["wall"] is not None

    @pytest.mark.usefixtures("relay")
    async def test_status_cjk_wall_wraps_within_the_table_width(
        self, ctx: CliContext
    ) -> None:
        """A CJK-heavy wall must wrap in the status line, not overflow."""

        cjk_message = "这是一段很长的中文文本用来测试自动换行是否正常工作" * 3
        await wall(ctx, cjk_message, "1h", clear=False)
        result = await status(ctx)
        assert not result.error
        lines = result.text.splitlines()
        assert len(lines) > 6  # base status lines + wrapped wall lines
        for line in lines:
            if not line.startswith("relay:"):  # a directory path is not wrapped
                assert visible_width(line) <= TABLE_WIDTH

    async def test_status_wall_escapes_neutralized(
        self, ctx: CliContext, relay: LocalRelay
    ) -> None:
        """A wall written past input sanitization can't inject escapes."""
        now = datetime.now(UTC)
        await relay.set_wall(
            WallPost(
                from_user="ev\x1b[2Kil",
                text="dep\x1b[2Jloy freeze",
                posted_at=now,
                expires_at=now + timedelta(hours=1),
            )
        )
        result = await status(ctx)
        assert "\x1b[2J" not in result.text
        assert "\x1b[2K" not in result.text
        assert "dep[2Jloy freeze" in result.text


class _Activation:
    """Reports one fixed activation line."""

    def status(self) -> str:
        return "Biff checkout: enabled"


class TestStatusActivation:
    async def test_the_activation_line_comes_from_the_context(
        self, ctx: CliContext
    ) -> None:
        result = await status(replace(ctx, activation=_Activation()))
        assert result.text.endswith("\nBiff checkout: enabled")
        json_data = result.json_data
        assert isinstance(json_data, dict)
        assert json_data["activation"] == "Biff checkout: enabled"

    async def test_a_session_in_no_checkout_has_no_activation_line(
        self, ctx: CliContext
    ) -> None:
        result = await status(ctx)
        assert "Biff checkout" not in result.text
        json_data = result.json_data
        assert isinstance(json_data, dict)
        assert "activation" not in json_data
