"""What a connection to biffd fails with: kinds a caller can tell apart."""

from __future__ import annotations

from biff.client.errors import (
    ConnectionLostError,
    DaemonUnreachableError,
    RequestTimeoutError,
    UnprovenDaemonError,
)


def test_a_lost_unreachable_or_unproven_daemon_is_a_connection_error() -> None:
    for kind in (ConnectionLostError, DaemonUnreachableError, UnprovenDaemonError):
        assert issubclass(kind, ConnectionError)


def test_a_request_that_gets_no_reply_in_time_is_a_timeout() -> None:
    assert issubclass(RequestTimeoutError, TimeoutError)
