"""Connecting fails, naming the cause, when the shared inbox stream cannot exist.

JetStream refuses ``add_stream`` both for a config that differs from an existing
stream (normal: reuse it) and for a stream it will not create at all, such as
one whose subjects another stream already holds.  Only the first may be used
as-is; the second must fail the connection with the server's reason instead of
leaving every later read to report the stream missing.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from nats.js.errors import BadRequestError, KeyNotFoundError, NotFoundError

from biff.daemon.stores.nats_missing import StoreMissingError
from biff.nats_relay import NatsRelay

_OVERLAP = "subjects overlap with an existing stream"


def _refused() -> BadRequestError:
    exc = BadRequestError()
    exc.description = _OVERLAP
    return exc


def _client(*, inbox_exists: bool) -> MagicMock:
    """A connected client whose JetStream refuses to create the inbox stream."""
    kv = MagicMock()
    kv.get = AsyncMock(side_effect=KeyNotFoundError())
    js = MagicMock()
    js.create_key_value = AsyncMock(return_value=kv)
    js.key_value = AsyncMock(return_value=kv)
    js.add_stream = AsyncMock(side_effect=_refused())
    js.stream_info = (
        AsyncMock(return_value=MagicMock())
        if inbox_exists
        else AsyncMock(side_effect=NotFoundError())
    )
    nc = MagicMock()
    nc.is_closed = False
    nc.is_connected = True
    nc.connect = AsyncMock()
    nc.close = AsyncMock()
    nc.jetstream = MagicMock(return_value=js)
    return nc


async def test_a_refused_inbox_that_does_not_exist_fails_the_connection() -> None:
    relay = NatsRelay(url="tls://fake:4222", repo_name="test")
    nc = _client(inbox_exists=False)
    with (
        patch(
            "biff.daemon.stores.nats_connector.NatsClient", MagicMock(return_value=nc)
        ),
        pytest.raises(StoreMissingError, match=_OVERLAP),
    ):
        await relay.get_session("kai:abc123")


async def test_a_refused_inbox_that_exists_is_used_as_is() -> None:
    relay = NatsRelay(url="tls://fake:4222", repo_name="test")
    nc = _client(inbox_exists=True)
    with patch(
        "biff.daemon.stores.nats_connector.NatsClient", MagicMock(return_value=nc)
    ):
        assert await relay.get_session("kai:abc123") is None
