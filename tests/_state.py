"""``create_state`` for tests: the real registry and display ``cli`` builds."""

from __future__ import annotations

from pathlib import Path
from typing import TypedDict, Unpack

from biff._cli_runtime import CliInvocation
from biff.cli_display import CliDisplay
from biff.models import BiffConfig
from biff.relay import Relay
from biff.relay_select import RelaySelector
from biff.server.channel_emitter import ChannelEmitter
from biff.server.daemon_arrivals import DaemonArrivals, DaemonGate
from biff.server.state import ServerState
from biff.server.state_factory import StateBlueprint


class StateFields(TypedDict, total=False):
    """The optional fields of a ``StateBlueprint``."""

    relay: Relay | None
    unread_path: Path | None
    unread_dir: Path | None
    tty: str | None
    dormant: bool
    follow_enablement: bool
    repo_root: Path | None
    repo_common_root: Path | None


def create_state(
    config: BiffConfig, data_dir: Path, **fields: Unpack[StateFields]
) -> ServerState:
    """Build a ``ServerState`` with the CLI's real repo toggle.

    The product's state holds no relay of its own (biffd holds the session), so
    a test that gives none gets the relay *config* selects in *data_dir*: tests
    drive the relay directly to stage what biffd would see.
    """
    if fields.get("relay") is None:
        dormant = fields.get("dormant", False)
        following = fields.get("follow_enablement", False)
        fields["relay"] = RelaySelector(config, data_dir).select(
            dormant=dormant and not following
        )
    state = StateBlueprint(
        config,
        CliInvocation.repo_toggle(),
        CliDisplay.status_display(),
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
            check=state.channel_check,
        ),
    )
    return state
