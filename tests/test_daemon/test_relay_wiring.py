"""The wiring that chooses the daemon's session resolver and relay pool."""

from __future__ import annotations

from typing import TYPE_CHECKING, NoReturn

import pytest

from biff.daemon.operations.credentials_home_resolver import CredentialsHomeResolver
from biff.daemon.operations.relays import RelayPool, ResolvedSession
from biff.daemon.operations.resolver import ResolveError
from biff.daemon.stores import disk_resolver
from biff.daemon.stores.harness_records import HarnessRecords
from biff.daemon.stores.relay_wiring import RelayWiring
from biff.relay import LocalRelay
from biff.wire.frame_client import Hello
from biff.wire.models import BiffConfig
from biff.wire.relay_seed import NO_RELAY_SETTINGS
from tests._resolved import without_checkout
from tests._unused import unused

if TYPE_CHECKING:
    from pathlib import Path

    from biff.daemon.domain.relay_port import Relay


def _session(tmp_path: Path) -> ResolvedSession:
    return without_checkout(
        config=BiffConfig(user="kai", repo_name="test"), data_dir=tmp_path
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


class _Resolver:
    def __init__(self, resolved: ResolvedSession) -> None:
        self._resolved = resolved

    async def resolve(self, hello: Hello) -> ResolvedSession:
        unused(hello)
        return self._resolved


def _hello(cwd: Path) -> Hello:
    return Hello(
        mac="0" * 64, client="cli", session_id="s-wiring", cwd=str(cwd), user="kai"
    )


@pytest.mark.asyncio
async def test_a_given_resolver_replaces_the_disk_resolver(tmp_path: Path) -> None:
    resolved = _session(tmp_path)

    resolver = RelayWiring(_Resolver(resolved), None, NO_RELAY_SETTINGS).resolver()

    assert isinstance(resolver, CredentialsHomeResolver)
    assert await resolver.resolve(_hello(tmp_path)) is resolved


@pytest.mark.asyncio
async def test_with_no_resolver_the_disk_resolver_loads_the_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(**_: object) -> NoReturn:
        raise ValueError("no config here")

    monkeypatch.setattr(disk_resolver, "load_cli_config", refuse)
    resolver = RelayWiring(None, None, NO_RELAY_SETTINGS).resolver()

    with pytest.raises(ResolveError):
        await resolver.resolve(_hello(tmp_path))


def test_the_records_are_kept_at_the_given_path(tmp_path: Path) -> None:
    records = RelayWiring(None, None, NO_RELAY_SETTINGS).records(tmp_path / "kept")

    assert isinstance(records, HarnessRecords)


def test_the_first_seed_note_is_empty_and_is_written_at_the_path(
    tmp_path: Path,
) -> None:
    path = tmp_path / "relay-seed"

    note = RelayWiring(None, None, NO_RELAY_SETTINGS).note_seed(path)

    assert note == ""
    assert path.exists()


def test_the_spill_starts_with_nothing_pending(tmp_path: Path) -> None:
    spill = RelayWiring.spill(tmp_path / "data", tmp_path / "run")

    assert spill.pending() == 0
