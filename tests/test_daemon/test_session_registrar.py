"""A registrar lists the session its hello names on the relay and times it."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from biff.daemon.domain.key_source import KeyTable
from biff.daemon.domain.role_source import RoleTable
from biff.daemon.operations.relays import ResolvedSession
from biff.daemon.operations.session_registrar import SessionRegistrar
from biff.daemon.stores.harness_records import HarnessRecords
from biff.relay import LocalRelay
from biff.wire.frame_client import Hello
from biff.wire.models import BiffConfig

if TYPE_CHECKING:
    from datetime import datetime
    from pathlib import Path


@final
class _NeverStamped:
    def touched_at(self) -> datetime | None:
        return None


async def test_a_registered_session_is_listed_on_its_relay(tmp_path: Path) -> None:
    relay = LocalRelay(tmp_path)
    resolved = ResolvedSession(
        config=BiffConfig(user="kai", repo_name="demo"),
        data_dir=tmp_path,
        repo_root=tmp_path,
        roles=RoleTable.empty(),
        keys=KeyTable.empty(),
        activation=None,
    )
    hello = Hello(
        mac="0" * 64, client="cli", session_id="s-reg", cwd=str(tmp_path), user="kai"
    )
    registrar = SessionRegistrar(heartbeat_interval=60.0, org_refresh_interval=60.0)
    session = await registrar.register(hello, resolved, relay, _NeverStamped())
    listed = await relay.get_sessions()
    assert (session.session_id, [s.user for s in listed]) == ("s-reg", ["kai"])


def test_a_registrar_table_starts_empty(tmp_path: Path) -> None:
    table = SessionRegistrar.table(
        heartbeat_interval=60.0,
        org_refresh_interval=60.0,
        records=HarnessRecords(tmp_path / "harness-sessions"),
    )
    assert table.statuses == ()
