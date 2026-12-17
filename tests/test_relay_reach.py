"""Tests for the NATS relay reachability probe doctor runs."""

from __future__ import annotations

from importlib import import_module
from pathlib import Path
from unittest.mock import AsyncMock, patch

import nats.errors
import pytest

from biff.commands.relay_reach import RelayReach
from biff.wire.models import RelayAuth
from tests._fake_nats_server import serving

_S3_BEARER = "s3cret-token"


class TestNatsConnectionAuthRedaction:
    """`RelayReach.connects` must never let a connect failure surface raw auth."""

    @pytest.mark.anyio()
    async def test_connect_failure_reports_unreachable_not_a_crash(self) -> None:
        auth = RelayAuth(token=_S3_BEARER)
        client = AsyncMock()
        client.connect.side_effect = TimeoutError("nats: timeout")
        with (
            patch("biff.commands.relay_reach.NatsClient", return_value=client),
            patch("biff.commands.relay_reach.asyncio.sleep", AsyncMock()),
        ):
            reachable = await RelayReach(
                "tls://relay.example.com:4222", auth, tls_handshake_first=False
            ).connects()
        assert reachable is False

    @pytest.mark.anyio()
    async def test_retry_attempt_still_carries_auth_kwargs(self) -> None:
        """Clearing auth_kwargs after attempt 0 must not starve the retry."""
        auth = RelayAuth(token=_S3_BEARER)
        seen_tokens: list[object] = []

        async def _fake_connect(*_args: object, **kwargs: object) -> object:
            seen_tokens.append(kwargs.get("token"))
            raise TimeoutError("nats: timeout")

        client = AsyncMock()
        client.connect.side_effect = _fake_connect
        with (
            patch("biff.commands.relay_reach.NatsClient", return_value=client),
            patch("biff.commands.relay_reach.asyncio.sleep", AsyncMock()),
        ):
            reachable = await RelayReach(
                "tls://relay.example.com:4222", auth, tls_handshake_first=False
            ).connects()
        assert reachable is False
        assert seen_tokens == ["s3cret-token", "s3cret-token"]

    @pytest.mark.anyio()
    async def test_a_successful_connect_is_closed_and_reported_reachable(
        self,
    ) -> None:
        client = AsyncMock()
        with patch("biff.commands.relay_reach.NatsClient", return_value=client):
            reachable = await RelayReach(
                "tls://relay.example.com:4222", None, tls_handshake_first=True
            ).connects()
        assert reachable is True
        client.close.assert_awaited_once()

    @pytest.mark.anyio()
    @pytest.mark.parametrize(
        "failure",
        [
            nats.errors.NoServersError(),
            import_module("nkeys").ErrInvalidSeed(),
            ValueError("nats: invalid url"),
            ConnectionRefusedError(),
        ],
    )
    async def test_every_connect_failure_reports_unreachable(
        self, failure: Exception
    ) -> None:
        client = AsyncMock()
        client.connect.side_effect = failure
        with (
            patch("biff.commands.relay_reach.NatsClient", return_value=client),
            patch("biff.commands.relay_reach.asyncio.sleep", AsyncMock()),
        ):
            reachable = await RelayReach(
                "tls://relay.example.com:4222", None, tls_handshake_first=False
            ).connects()
        assert reachable is False

    @pytest.mark.anyio()
    async def test_a_bug_in_connecting_is_not_reported_as_unreachable(self) -> None:
        client = AsyncMock()
        client.connect.side_effect = RuntimeError("bug")
        with (
            patch("biff.commands.relay_reach.NatsClient", return_value=client),
            patch("biff.commands.relay_reach.asyncio.sleep", AsyncMock()),
            pytest.raises(RuntimeError, match="bug"),
        ):
            await RelayReach(
                "tls://relay.example.com:4222", None, tls_handshake_first=False
            ).connects()

    @pytest.mark.anyio()
    async def test_a_seedless_creds_file_is_left_to_the_caller(
        self, tmp_path: Path
    ) -> None:
        """nats raises ``TypeError`` signing with no seed; the probe lets it out."""
        creds = tmp_path / "relay.creds"
        creds.write_text(
            "-----BEGIN NATS USER JWT-----\neyJ0eXAi.eyJqdGki.c2ln\n"
            "------END NATS USER JWT------\n"
        )
        async with serving() as port:
            probe = RelayReach(
                f"nats://127.0.0.1:{port}",
                RelayAuth(user_credentials=str(creds)),
                tls_handshake_first=False,
            )
            with pytest.raises(TypeError):
                await probe.connects()
