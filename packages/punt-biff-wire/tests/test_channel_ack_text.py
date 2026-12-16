"""Tests for ``biff.wire.channel_ack_text``."""

from __future__ import annotations

from biff.wire.channel_ack_text import CHANNEL_ACK_DESCRIPTION, LIVE, NOT_ACCEPTED


class TestChannelAckText:
    def test_the_description_tells_the_model_to_call_with_the_token(self) -> None:
        assert "channel_ack with token" in CHANNEL_ACK_DESCRIPTION
        assert "say nothing to the user" in CHANNEL_ACK_DESCRIPTION

    def test_the_two_answers_differ(self) -> None:
        assert LIVE != NOT_ACCEPTED
        assert NOT_ACCEPTED.endswith("nothing changed.")
