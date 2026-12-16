"""Tests for ``biff.mcp.channel_unavailable``."""

from __future__ import annotations

import pytest

from biff.mcp.channel_unavailable import ChannelUnavailableError


def test_the_error_carries_its_reason() -> None:
    with pytest.raises(ChannelUnavailableError, match="no session"):
        raise ChannelUnavailableError("no session")


def test_the_error_is_an_exception_not_a_transport_error() -> None:
    assert issubclass(ChannelUnavailableError, Exception)
    assert not issubclass(ChannelUnavailableError, OSError)
