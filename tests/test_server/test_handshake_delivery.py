"""Tests for the notification debt this server process holds."""

from __future__ import annotations

from biff.server.handshake_delivery import HandshakeDelivery


def test_the_process_holds_one_delivery() -> None:
    HandshakeDelivery.reset()

    assert HandshakeDelivery.for_process() is HandshakeDelivery.for_process()


def test_reset_replaces_the_delivery() -> None:
    before = HandshakeDelivery.for_process()

    HandshakeDelivery.reset()

    assert HandshakeDelivery.for_process() is not before
