"""Unit tests for NatsRelay's TLS handshake mode.

Regression coverage for the production incident where ``biff who`` hung
indefinitely against a relay behind a TLS-terminating load balancer.
nats.py's default (opportunistic TLS: read a plaintext INFO line first,
upgrade only if it advertises ``tls_required``) never completes against a
proxy expecting a TLS ClientHello as the first bytes on the wire.

``tls_handshake_first`` is an explicit opt-in, not inferred from the URL
scheme -- a first attempt at this fix keyed off ``tls://`` alone, which
broke the *default* demo relay (``tls://connect.ngs.global``, a native-TLS
nats-server that genuinely needs the opportunistic flow biff-relay's
proxy setup doesn't). Both deployment shapes use ``tls://``; only an
explicit operator signal can tell them apart.

These tests mock the connection, so they run in tiers 1-2 (no ``nats``
marker, no real server).
"""

from __future__ import annotations

from collections.abc import Callable
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from biff.nats_relay import NatsRelay


def _fake_nc() -> MagicMock:
    nc = MagicMock()
    nc.is_closed = False
    nc.close = AsyncMock()
    return nc


class TestConnectPassesTlsHandshakeFirst:
    """``_open_connection`` must actually thread the option into nats.connect."""

    @pytest.mark.anyio()
    async def test_flag_set_dials_with_handshake_first(self) -> None:
        relay = NatsRelay(
            url="tls://relay.example.com:4222",
            tls_handshake_first=True,
            repo_name="test",
        )
        relay._link._provision = AsyncMock(  # type: ignore[method-assign]
            return_value=(MagicMock(), MagicMock(), MagicMock())
        )
        nc = _fake_nc()
        connect = nc.connect = AsyncMock()
        with patch("biff.daemon.stores.nats_connector.NatsClient", return_value=nc):
            await relay._link.ensure_connected()

        assert connect.await_args is not None
        assert connect.await_args.kwargs["tls_handshake_first"] is True

    @pytest.mark.anyio()
    async def test_default_omits_handshake_first(self) -> None:
        # Covers the demo relay's shape: tls://connect.ngs.global, native
        # TLS, no explicit flag -- must stay on nats.py's opportunistic
        # default or this exact scenario regresses (WRONG_VERSION_NUMBER).
        relay = NatsRelay(url="tls://connect.ngs.global", repo_name="test")
        relay._link._provision = AsyncMock(  # type: ignore[method-assign]
            return_value=(MagicMock(), MagicMock(), MagicMock())
        )
        nc = _fake_nc()
        connect = nc.connect = AsyncMock()
        with patch("biff.daemon.stores.nats_connector.NatsClient", return_value=nc):
            await relay._link.ensure_connected()

        assert connect.await_args is not None
        assert connect.await_args.kwargs["tls_handshake_first"] is False

    @pytest.mark.anyio()
    async def test_flag_set_on_a_plain_nats_url_still_requests_it(self) -> None:
        # The flag is an explicit opt-in -- NatsRelay doesn't second-guess
        # it against the URL scheme. Misconfiguring nats:// + the flag is
        # the operator's error to surface via a failed connect, not
        # something to silently correct here.
        relay = NatsRelay(
            url="nats://localhost:4222", tls_handshake_first=True, repo_name="test"
        )
        relay._link._provision = AsyncMock(  # type: ignore[method-assign]
            return_value=(MagicMock(), MagicMock(), MagicMock())
        )
        nc = _fake_nc()
        connect = nc.connect = AsyncMock()
        with patch("biff.daemon.stores.nats_connector.NatsClient", return_value=nc):
            await relay._link.ensure_connected()

        assert connect.await_args is not None
        assert connect.await_args.kwargs["tls_handshake_first"] is True


def _build_with(build: Callable[..., NatsRelay], **options: str) -> NatsRelay:
    """Call *build* with *options* the constructor's own signature would reject."""
    return build("nats://localhost:4222", **options)


class TestConstructorOptions:
    """The keyword options are the four named ones, and only those."""

    def test_a_misspelt_option_is_refused(self) -> None:
        with pytest.raises(TypeError, match="repo_nam"):
            _build_with(NatsRelay, repo_nam="test")
