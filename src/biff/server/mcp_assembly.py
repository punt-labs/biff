"""Build the MCP server, answering its tools from biffd."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

from biff.server.caller_policy import CallerPolicy
from biff.server.daemon_channel import DaemonChannelFeed
from biff.server.daemon_channel_tools import DaemonChannelAck
from biff.server.daemon_descriptions import DaemonDescriptions
from biff.server.daemon_talk_tools import DaemonTalkTools
from biff.server.daemon_tools import DaemonReadTools
from biff.server.daemon_write_tools import DaemonWriteTools
from biff.server.launch import McpLaunch
from biff.server.server_factory import ServerFactory
from biff.wire.config import ResolvedConfig

if TYPE_CHECKING:
    from biff.client.config_files_port import ConfigFiles
    from biff.client.repo_toggle_port import RepoToggle
    from biff.client.status_display import StatusDisplay
    from biff.server.channel_server import ChannelServer
    from biff.server.mcp_link import McpLink
    from biff.server.state import ServerState

__all__ = ["McpAssembly"]

logger = logging.getLogger(__name__)

_FAMILIES: Final = (DaemonReadTools, DaemonWriteTools, DaemonTalkTools)


@dataclass(frozen=True, slots=True)
class McpAssembly:
    """The resolved process configuration, and the server it asks for."""

    resolved: ResolvedConfig
    # `biff mcp --user`, None without it: the launch's own caller policy.
    user: str | None
    # The user either --user spelling names, None for none: what biffd is told.
    named_user: str | None
    toggle: RepoToggle
    config_files: ConfigFiles
    display: StatusDisplay

    def server(self) -> ChannelServer[ServerState]:
        """Create the server; biffd answers every tool and holds the session."""
        launch = McpLaunch(self.resolved, self.toggle, self.config_files, self.display)
        state = launch.state()
        # Only a --user name goes to biffd. Without one biffd resolves the user,
        # as it does for the session's hooks, so the two cannot name different
        # users for one session and have every call refused.
        link = launch.link(user=self.named_user or "", cwd=str(Path.cwd()))
        self.feed_channel_from(link, state)
        caller = CallerPolicy.for_launch(self.user)
        server = ServerFactory.create_server(state, default_caller=caller)
        self.answer_from(link, server, state)
        return server

    @staticmethod
    def feed_channel_from(link: McpLink, state: ServerState) -> DaemonChannelFeed:
        """Have *state*'s channel events come from biffd's subscription.

        The emitter is set before the server is created, so the channel loop
        serves the one that reads biffd; the feed follows the session the
        server binds to.
        """
        feed = DaemonChannelFeed(
            link=link, check=state.channel_check, hub=state.snapshots
        )
        object.__setattr__(state, "emitter", feed.emitter)
        object.__setattr__(state, "session_bound", feed.bind)
        object.__setattr__(state, "activation_detached", feed.unbind)
        return feed

    @staticmethod
    def answer_from(
        link: McpLink, server: ChannelServer[ServerState], state: ServerState
    ) -> DaemonDescriptions:
        """Have *server* ask biffd, through *link*; return what shows its answers.

        biffd also gives the session its tty name, which *state* asks it for.
        """
        descriptions = DaemonDescriptions(server, state, link)
        state.snapshots.show_in(descriptions)
        object.__setattr__(state, "biffd_tty_name", descriptions.tty_name)
        for family in _FAMILIES:
            family(server, state, descriptions).register()
        # ``channel_ack`` exists only while channel mode serves: biffd's answers it.
        server.attach_channel_tools(DaemonChannelAck(server, state, link).register)
        return descriptions
