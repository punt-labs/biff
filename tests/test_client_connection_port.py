"""Tests for ``biff.client.connection_port``."""

from __future__ import annotations

import inspect

import pytest

from biff.client.connection import DaemonClient
from biff.client.connection_port import DaemonConnection

_METHODS = ["request", "request_held", "subscribe", "next_event", "close"]


def test_the_port_asks_for_exactly_the_calls_the_mcp_link_makes() -> None:
    asked = {
        name
        for name, value in vars(DaemonConnection).items()
        if not name.startswith("_") and callable(value)
    }
    assert asked == set(_METHODS)


@pytest.mark.parametrize("method", _METHODS)
def test_the_daemon_client_takes_the_arguments_the_port_names(method: str) -> None:
    port = inspect.signature(getattr(DaemonConnection, method)).parameters
    concrete = inspect.signature(getattr(DaemonClient, method)).parameters
    assert {name: p.kind for name, p in port.items() if name != "self"} == {
        name: p.kind for name, p in concrete.items() if name != "self"
    }
    assert inspect.iscoroutinefunction(
        getattr(DaemonConnection, method)
    ) == inspect.iscoroutinefunction(getattr(DaemonClient, method))
