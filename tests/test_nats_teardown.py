"""Tests for NatsTeardown — Python 3.14+ SSL teardown suppression."""

from __future__ import annotations

import ssl
from unittest.mock import AsyncMock

import pytest

from biff.wire.nats_teardown import NatsTeardown


class TestNatsTeardown:
    """Verify close suppresses only the specific SSL teardown error."""

    async def test_suppresses_close_notify_error(self) -> None:
        nc = AsyncMock()
        msg = (
            "[SSL: APPLICATION_DATA_AFTER_CLOSE_NOTIFY]"
            " application data after close notify"
        )
        nc.close.side_effect = ssl.SSLError(1, msg)
        await NatsTeardown.close(nc)  # should not raise
        nc.close.assert_awaited_once()

    async def test_raises_other_ssl_errors(self) -> None:
        nc = AsyncMock()
        msg = "[SSL: CERTIFICATE_VERIFY_FAILED] verify failed"
        nc.close.side_effect = ssl.SSLError(1, msg)
        with pytest.raises(ssl.SSLError, match="VERIFY_FAILED"):
            await NatsTeardown.close(nc)

    async def test_normal_close(self) -> None:
        nc = AsyncMock()
        await NatsTeardown.close(nc)
        nc.close.assert_awaited_once()
