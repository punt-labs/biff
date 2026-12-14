"""The wiring that chooses the daemon's session resolver and relay pool."""

from __future__ import annotations

from typing import TYPE_CHECKING

from biff.daemon.credentials_home_resolver import CredentialsHomeResolver
from biff.daemon.relay_wiring import RelayWiring
from biff.daemon.relays import RelayPool, ResolvedSession
from biff.models import BiffConfig
from biff.relay import LocalRelay
from biff.relay_seed import NO_RELAY_SETTINGS

if TYPE_CHECKING:
    from pathlib import Path

    from biff.relay_port import Relay


def _session(tmp_path: Path) -> ResolvedSession:
    return ResolvedSession(
        config=BiffConfig(user="kai", repo_name="test"),
        data_dir=tmp_path,
        repo_root=None,
    )


def test_a_given_relay_factory_is_the_one_the_pool_opens_relays_with(
    tmp_path: Path,
) -> None:
    opened: list[Relay] = []

    def factory(resolved: ResolvedSession) -> Relay:
        opened.append(LocalRelay(resolved.data_dir))
        return opened[-1]

    pool = RelayWiring(None, factory, NO_RELAY_SETTINGS).pool()

    assert isinstance(pool, RelayPool)
    assert pool.acquire(_session(tmp_path)) is opened[0]


def test_with_no_factory_the_pool_opens_the_relay_the_config_selects(
    tmp_path: Path,
) -> None:
    pool = RelayWiring(None, None, NO_RELAY_SETTINGS).pool()

    assert isinstance(pool.acquire(_session(tmp_path)), LocalRelay)


def test_the_resolver_keeps_the_seeded_credentials_home() -> None:
    resolver = RelayWiring(None, None, NO_RELAY_SETTINGS).resolver()

    assert isinstance(resolver, CredentialsHomeResolver)
