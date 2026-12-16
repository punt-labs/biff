"""The relays a test daemon's pool opened, so a test can read the ones biffd uses."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import pytest

from biff.daemon.stores.relay_wiring import RelayWiring
from biff.nats_relay import NatsRelay

if TYPE_CHECKING:
    from biff.daemon.domain.relay_port import Relay
    from biff.daemon.operations.relays import ResolvedSession

__all__ = ["DaemonRelays"]


@dataclass
class DaemonRelays:
    """A relay factory that remembers what it built, by repository name.

    Hand it to ``running(...)`` as the relay factory: it builds what the session's
    config selects, as the daemon does, and keeps the relay so the test can hold
    biffd's own connection rather than one of its own.
    """

    built: dict[str, Relay] = field(default_factory=dict[str, "Relay"])

    def __call__(self, resolved: ResolvedSession) -> Relay:
        """Build the relay *resolved* selects, and remember it."""
        relay = RelayWiring.selecting()(resolved)
        self.built[resolved.config.repo_name] = relay
        return relay

    def nats(self, repo: str) -> NatsRelay:
        """Return the ``NatsRelay`` biffd opened for *repo*; fail if it is not one."""
        relay = self.built.get(repo)
        if not isinstance(relay, NatsRelay):
            pytest.fail(f"biffd's relay for {repo!r} is {relay!r}, not a NatsRelay")
        return relay

    async def replace_client(self, repo: str) -> NatsRelay:
        """Close biffd's NATS client for *repo* and dial a fresh one; return its relay.

        This is what the relay does after a forced reconnect: the client object
        is replaced and ``connection_generation`` rises, while the session rows
        and inbox consumers on the server stay.

        Raises:
            AssertionError: The relay did not dial a new client.
        """
        relay = self.nats(repo)
        bound = relay.connection_generation
        await (await relay.get_nc()).close()
        await relay.get_nc()  # dial the fresh client
        assert relay.connection_generation > bound
        return relay
