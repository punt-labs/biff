"""Tests for ``biff.wire.default_port``."""

from __future__ import annotations

from biff.wire.default_port import DEFAULT_PORT


class TestDefaultPort:
    def test_the_daemon_listens_in_the_reserved_block(self) -> None:
        assert 8420 <= DEFAULT_PORT <= 8430

    def test_the_port_is_8424(self) -> None:
        assert DEFAULT_PORT == 8424
