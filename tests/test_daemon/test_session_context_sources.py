"""A session hands its commands the roles, keys and activation its resolver gave."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from biff.daemon.operations.relays import ResolvedSession
from biff.daemon.operations.session_registrar import SessionRegistrar
from biff.relay import LocalRelay
from biff.wire.frame_client import Hello
from biff.wire.models import BiffConfig
from tests._unused import unused

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import datetime
    from pathlib import Path

    from biff.wire.models import UserSession
    from biff.wire.role_entry import RoleEntry


@final
class _Roles:
    def roles_of(self, handle: str) -> tuple[RoleEntry, ...]:
        unused(handle)
        return ()


@final
class _Keys:
    async def lookup(self, sessions: Iterable[UserSession]) -> dict[str, str]:
        unused(sessions)
        return {}


@final
class _Activation:
    def status(self) -> str:
        return "on"


@final
class _NeverStamped:
    def touched_at(self) -> datetime | None:
        return None


async def test_the_session_context_carries_the_resolved_sources(
    tmp_path: Path,
) -> None:
    roles, keys, activation = _Roles(), _Keys(), _Activation()
    resolved = ResolvedSession(
        config=BiffConfig(user="kai", repo_name="demo"),
        data_dir=tmp_path,
        repo_root=tmp_path,
        roles=roles,
        keys=keys,
        activation=activation,
    )
    hello = Hello(
        mac="0" * 64, client="cli", session_id="s-src", cwd=str(tmp_path), user="kai"
    )
    registrar = SessionRegistrar(heartbeat_interval=60.0, org_refresh_interval=60.0)
    session = await registrar.register(
        hello, resolved, LocalRelay(tmp_path), _NeverStamped()
    )
    context = session.context
    assert (context.roles, context.keys, context.activation) == (
        roles,
        keys,
        activation,
    )
