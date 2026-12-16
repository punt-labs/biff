"""A relay URL written without its scheme never reaches a reply, as a "host"."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import pytest

from biff.client.connection import DaemonClient
from biff.client.errors import DaemonError
from biff.client.identity import ClientIdentity
from biff.daemon.stores.disk_resolver import DiskResolver
from biff.daemon.stores.relay_wiring import RelayWiring
from biff.daemon.stores.server import BiffDaemon
from biff.wire.relay_seed import RelaySeed
from biff.wire.run_dir import RunDir
from biff.wire.session_store import CliSessionStore

if TYPE_CHECKING:
    from pathlib import Path

_Q: Final = "QZXJ7WKVPM9R"


async def test_a_schemeless_relay_url_in_a_repository_is_not_shown_as_a_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    repo = tmp_path / "work" / "repo"
    (repo / ".punt-labs" / "biff").mkdir(parents=True)
    (repo / ".git").mkdir()
    (repo / ".punt-labs" / "biff" / "config.yaml").write_text(f"relay:\n  url: {_Q}\n")
    run_dir = RunDir(tmp_path / "run")
    daemon = BiffDaemon(
        run_dir=run_dir,
        port=0,
        sessions=CliSessionStore(home / ".punt-labs" / "biff" / "sessions"),
        relays=BiffDaemon.Relays(
            resolver=DiskResolver(),
            relay_factory=RelayWiring.selecting(),
            relay_seed=RelaySeed.of({}),
        ),
        timings=BiffDaemon.Timings(attach_timeout=5.0),
    )
    await daemon.start()
    try:
        with pytest.raises(DaemonError) as refused:
            await DaemonClient.connect(
                run_dir=run_dir,
                port=daemon.port,
                identity=ClientIdentity(
                    client="cli",
                    session_id="s-url",
                    main_agent_id="m1",
                    cwd=str(repo),
                    user="kai",
                ),
            )
    finally:
        await daemon.stop()

    said = str(refused.value).lower()
    assert (_Q.lower() in said, "<unknown host>" in said) == (False, True)
