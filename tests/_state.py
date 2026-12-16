"""``create_state`` for tests: the real registry and display ``cli`` builds."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TypedDict, Unpack

from biff.cli.runtime import CliInvocation
from biff.commands.cli_display import status_display
from biff.commands.yaml_config_files import YamlConfigFiles
from biff.mcp.channel_emitter import ChannelEmitter
from biff.mcp.daemon_arrivals import DaemonArrivals, DaemonGate
from biff.mcp.state import ServerState
from biff.mcp.state_factory import StateBlueprint
from biff.wire.models import BiffConfig
from biff.wire.tty import build_session_key


class StateFields(TypedDict, total=False):
    """The optional fields of a ``StateBlueprint``."""

    unread_path: Path | None
    unread_dir: Path | None
    tty: str | None
    dormant: bool
    markers: Callable[[], bool] | None
    repo_root: Path | None
    repo_common_root: Path | None


def session_key_of(state: ServerState) -> str:
    """Return the ``{user}:{tty}`` key of the session *state* is bound to."""
    return build_session_key(state.config.user, state.tty)


def create_state(config: BiffConfig, **fields: Unpack[StateFields]) -> ServerState:
    """Build a ``ServerState`` with the CLI's real repo toggle.

    The state holds no relay: biffd holds the session and its relay.
    """
    state = StateBlueprint(
        config,
        CliInvocation.repo_toggle(),
        YamlConfigFiles(),
        status_display(),
        **fields,
    ).build()
    # ``McpAssembly.feed_channel_from`` gives the product's state its emitter; a
    # test that has no biffd link gets one over arrivals that never change.
    arrivals = DaemonArrivals()
    object.__setattr__(
        state,
        "emitter",
        ChannelEmitter(
            lambda: None,
            arrivals=arrivals,
            gate=DaemonGate(arrivals),
            tuning=ChannelEmitter.Tuning(check=state.channel_check),
        ),
    )
    return state
