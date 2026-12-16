"""Tests for parsing one mailbox line: blank, valid, or invalid and reported once."""

from __future__ import annotations

import logging

import pytest

from biff.daemon.domain.mailbox_line import parse_mailbox_line
from biff.wire.models import Message


def _message_json() -> str:
    return Message(from_user="kai", to_user="eric", body="hello").model_dump_json()


def test_a_valid_line_is_the_message() -> None:
    parsed = parse_mailbox_line(_message_json())
    assert parsed is not None
    assert parsed.body == "hello"


@pytest.mark.parametrize("line", ["", "   ", "\n"])
def test_a_blank_line_is_none_and_silent(
    line: str, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.ERROR, logger="biff.daemon.domain.mailbox_line"):
        assert parse_mailbox_line(line) is None
    assert caplog.text == ""


def test_an_invalid_line_is_none_and_names_the_fields_not_the_body(
    caplog: pytest.LogCaptureFixture,
) -> None:
    line = '{"id": "m-1", "body": "secret text"}'
    with caplog.at_level(logging.ERROR, logger="biff.daemon.domain.mailbox_line"):
        assert parse_mailbox_line(line) is None
    assert "id m-1" in caplog.text
    assert "from_user" in caplog.text
    assert "secret text" not in caplog.text


def test_text_that_is_not_json_is_reported_without_its_text(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.ERROR, logger="biff.daemon.domain.mailbox_line"):
        assert parse_mailbox_line("not json at all") is None
    assert "id unknown" in caplog.text
    assert "not json at all" not in caplog.text


def test_the_same_bad_line_is_reported_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    line = '{"id": "m-2", "body": "again"}'
    with caplog.at_level(logging.ERROR, logger="biff.daemon.domain.mailbox_line"):
        parse_mailbox_line(line)
        parse_mailbox_line(line)
    assert caplog.text.count("Skipping a mailbox message") == 1
