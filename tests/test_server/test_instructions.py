"""Tests for the MCP server receive/poll guidance and the /biff:read command.

The server tells clients when to poll and which tools to call directly.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from biff.daemon.operations.talk_state import TalkState
from biff.mcp.channel_handshake import ChannelHandshake
from biff.mcp.talk_description import TALK_BASE_DESCRIPTION, TalkDescription
from biff.relay import LocalRelay
from tests._daemon_rig import DaemonCaller, kai, rig

__all__ = ["kai", "rig"]

_COMMANDS = Path(__file__).resolve().parents[2] / "plugin" / "commands"

if not _COMMANDS.is_dir():
    # A relocated plugin surface must fail collection, not quietly flip
    # ``_DEV_PLUGIN`` to False and turn the dev-command assertions below into
    # skips that report as a passing run.
    raise RuntimeError(f"plugin commands directory not found: {_COMMANDS}")

# The ``*-dev.md`` command files are a dev-plugin-only artifact:
# ``scripts/release-plugin.sh`` deletes them when swapping to the prod plugin
# for a release. Assertions on their existence are only valid in the dev state.
_DEV_PLUGIN = (_COMMANDS / "read-dev.md").is_file()


class TestServerInstructions:
    """The server instructions teach the agent how to stay responsive."""

    def test_teaches_passive_pull(self, kai: DaemonCaller) -> None:
        text = kai.server.instructions or ""
        assert "passive" in text.lower()
        # Unified command: "/biff:read 5m" starts polling; "/biff:read" checks now.
        assert "/biff:read 5m" in text
        assert "/biff:read 1m" in text

    def test_checks_directly_without_markers(self, kai: DaemonCaller) -> None:
        text = kai.server.instructions or ""
        assert "[TALK]" not in text
        assert "tools/list_changed" not in text
        assert "unread" in text

    def test_names_receive_tools(self, kai: DaemonCaller) -> None:
        text = kai.server.instructions or ""
        assert "talk_read" in text
        assert "read_messages" in text

    def test_passive_commands_do_not_promise_a_scheduler(
        self, kai: DaemonCaller
    ) -> None:
        text = kai.server.instructions or ""
        assert "only with a host scheduler" in text
        assert "does not start a turn" in text


class TestTalkDescriptionMarker:
    """``_talk_description`` emits the ``[TALK]`` marker the read command checks."""

    def _talk(self, tmp_path: Path) -> TalkState:
        return TalkState(
            relay=LocalRelay(tmp_path), user="kai", tty="t", session_key="kai:t"
        )

    def test_idle_has_no_marker(self, tmp_path: Path) -> None:
        assert TalkDescription.of(self._talk(tmp_path)) == TALK_BASE_DESCRIPTION
        assert "[TALK]" not in TALK_BASE_DESCRIPTION

    def test_pending_invite_has_marker(self, tmp_path: Path) -> None:
        talk = self._talk(tmp_path)
        talk.receive(
            {
                "type": "invite",
                "from": "eric",
                "from_key": "eric:x",
                "body": "hi",
                "to_key": "kai:t",
            }
        )
        talk.drain_for_agent()  # record the pending invite
        assert TalkDescription.of(talk).startswith("[TALK]")


class TestReadCommand:
    """The unified /biff:read: a duration starts polling; no arg checks now."""

    def test_prod_exists(self) -> None:
        assert (_COMMANDS / "read.md").is_file()

    @pytest.mark.skipif(
        not _DEV_PLUGIN,
        reason="dev commands are removed in a prod release build (release-plugin.sh)",
    )
    def test_dev_exists(self) -> None:
        assert (_COMMANDS / "read-dev.md").is_file()

    def test_prod_check_now_calls_the_tools_directly(self) -> None:
        text = (_COMMANDS / "read.md").read_text()
        assert "biff statusline" not in text
        assert "mcp__plugin_biff_tty__talk_read" in text
        assert "mcp__plugin_biff_tty__read_messages" in text

    def test_prod_duration_form_sets_interval_and_loop(self) -> None:
        text = (_COMMANDS / "read.md").read_text()
        assert "mcp__plugin_biff_tty__set_poll_interval" in text
        assert "CronCreate" in text

    @pytest.mark.skipif(
        not _DEV_PLUGIN,
        reason="dev commands are removed in a prod release build (release-plugin.sh)",
    )
    def test_dev_routes_to_dev_plugin(self) -> None:
        text = (_COMMANDS / "read-dev.md").read_text()
        assert "biff statusline" not in text
        assert "mcp__plugin_biff-dev_tty__talk_read" in text
        assert "mcp__plugin_biff-dev_tty__read_messages" in text
        assert "mcp__plugin_biff-dev_tty__set_poll_interval" in text


class TestChannelModeInstructions:
    """Channel mode says events arrive on their own; polling is a fallback."""

    def test_the_default_instructions_teach_passive_polling(
        self, kai: DaemonCaller
    ) -> None:
        text = kai.server.instructions or ""
        assert "NOTHING wakes you between turns" in text
        assert "/biff:read 5m" in text
        assert "permission" not in text

    def test_channel_mode_drops_the_passive_text_and_keeps_the_rest(
        self, kai: DaemonCaller
    ) -> None:
        server = kai.server
        ChannelHandshake.open(server, server.channel_link, kai.state.emitter)
        text = server.instructions or ""
        assert "NOTHING wakes you between turns" not in text
        assert "/biff:read 5m" not in text
        assert text.startswith("Biff is a communication tool for software engineers.")
        assert "never reformat" in text  # the output-format paragraph stays

    def test_channel_mode_names_polling_only_as_a_fallback(
        self, kai: DaemonCaller
    ) -> None:
        server = kai.server
        ChannelHandshake.open(server, server.channel_link, kai.state.emitter)
        text = server.instructions or ""
        assert "arrive on their own" in text
        assert "if your client supports channels" in text
        assert "permission" not in text
        assert "only with a host scheduler" in text
        assert "startup note says channels are not live or may not be live" in text
        assert "/biff:read 2m" in text
        assert "/biff-dev:read-dev 2m" in text
