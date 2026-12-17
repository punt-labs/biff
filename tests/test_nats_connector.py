"""What a NATS connector holds before it dials, and what it reports of a dial."""

from __future__ import annotations

from importlib import import_module
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from biff.daemon.stores.nats_connection import NatsSupport
from biff.daemon.stores.nats_connector import NatsConnector, NatsTarget
from biff.daemon.stores.nats_health import ConnectionHealth
from biff.daemon.stores.nats_provision import NatsProvision
from biff.wire.models import RelayAuth, RelayConnectError

_URL = "tls://fake:4222"
_CANARY = "s3cret-token"


def _target(auth: RelayAuth | None = None) -> NatsTarget:
    return NatsTarget(url=_URL, auth=auth, name="biff", tls_handshake_first=False)


def _connector(auth: RelayAuth | None = None) -> NatsConnector:
    setup = NatsSupport()
    return NatsConnector(
        _target(auth), NatsProvision("t", setup), ConnectionHealth(_URL), setup
    )


def test_a_target_does_not_print_its_credentials() -> None:
    target = _target(RelayAuth(token=_CANARY))
    assert _CANARY not in repr(target)


def test_a_new_connector_holds_no_client_and_no_handles() -> None:
    connector = _connector()
    assert (connector._nc, connector._cached_handles()) == (None, None)


async def test_a_connector_dials_once_for_the_handles_it_provisions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector = _connector()
    dial = AsyncMock(return_value=MagicMock(is_closed=False))
    handles = (MagicMock(), MagicMock(), MagicMock())
    monkeypatch.setattr(connector, "_dial", dial)
    monkeypatch.setattr(connector, "_provision", AsyncMock(return_value=handles))
    await connector.ensure_connected()
    await connector.ensure_connected()
    assert dial.await_count == 1
    assert connector._generation == 1


async def test_a_refused_dial_names_the_host_and_never_the_credential() -> None:
    connector = _connector(RelayAuth(token=_CANARY))
    nc = MagicMock()
    nc.connect = AsyncMock(side_effect=OSError(f"{_CANARY} refused"))
    nc.close = AsyncMock()
    with (
        patch("biff.daemon.stores.nats_connector.NatsClient", return_value=nc),
        pytest.raises(RelayConnectError) as caught,
    ):
        await connector._dial()
    assert _CANARY not in str(caught.value)
    assert caught.value.__context__ is None


async def test_a_bad_nkeys_seed_is_refused_without_its_cause() -> None:
    connector = _connector(RelayAuth(token=_CANARY))
    nc = MagicMock()
    nc.connect = AsyncMock(side_effect=import_module("nkeys").NkeysError(_CANARY))
    nc.close = AsyncMock()
    with (
        patch("biff.daemon.stores.nats_connector.NatsClient", return_value=nc),
        pytest.raises(RelayConnectError) as caught,
    ):
        await connector._dial()
    assert (_CANARY in str(caught.value), caught.value.__context__) == (False, None)


@pytest.mark.parametrize(
    "fault",
    [TypeError("bug"), TypeError("'NoneType' object is not subscriptable")],
    ids=["code-bug", "seedless-creds"],
)
async def test_any_fault_in_a_dial_becomes_the_redacted_error(fault: Exception) -> None:
    connector = _connector(RelayAuth(token=_CANARY))
    nc = MagicMock()
    nc.connect = AsyncMock(side_effect=fault)
    nc.close = AsyncMock()
    with (
        patch("biff.daemon.stores.nats_connector.NatsClient", return_value=nc),
        pytest.raises(RelayConnectError) as caught,
    ):
        await connector._dial()
    assert (_CANARY in str(caught.value), caught.value.__context__) == (False, None)
    nc.close.assert_awaited_once()
