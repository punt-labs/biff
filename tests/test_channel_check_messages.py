"""The channel check's request and reply values and their wire form."""

from __future__ import annotations

import pytest

from biff.daemon.domain.channel_check_messages import CheckAck, CheckRequest


class TestCheckRequest:
    def test_round_trips_through_the_wire_form(self) -> None:
        request = CheckRequest("_INBOX.abc")
        assert CheckRequest.from_payload(request.to_payload()) == request

    def test_rejects_bytes_that_are_not_json(self) -> None:
        with pytest.raises(ValueError, match="request is not JSON"):
            CheckRequest.from_payload(b"not json")

    def test_rejects_json_that_is_not_an_object(self) -> None:
        with pytest.raises(ValueError, match="request is not an object"):
            CheckRequest.from_payload(b"[1]")

    def test_rejects_an_object_with_no_reply_subject(self) -> None:
        with pytest.raises(ValueError, match="names no reply subject"):
            CheckRequest.from_payload(b'{"reply": 3}')


class TestCheckAck:
    def test_round_trips_through_the_wire_form(self) -> None:
        ack = CheckAck("kai:t", "tok")
        assert CheckAck.from_payload(ack.to_payload()) == ack

    def test_rejects_bytes_that_are_not_json(self) -> None:
        with pytest.raises(ValueError, match="acknowledgement is not JSON"):
            CheckAck.from_payload(b"{")

    def test_rejects_an_object_missing_the_token(self) -> None:
        with pytest.raises(ValueError, match="lacks session_key or token"):
            CheckAck.from_payload(b'{"session_key": "kai:t"}')
