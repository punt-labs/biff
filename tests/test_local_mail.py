"""Mail of a local relay: inbox files, delivered, fetched and marked."""

from __future__ import annotations

from pathlib import Path

import pytest

from biff.relay import LocalRelay
from biff.wire.models import Message


@pytest.fixture
def relay(tmp_path: Path) -> LocalRelay:
    return LocalRelay(data_dir=tmp_path)


def test_a_local_relay_keeps_mail_until_it_is_marked_read() -> None:
    assert LocalRelay.consumes_on_fetch is False


async def test_the_same_message_delivered_twice_is_one_message(
    relay: LocalRelay,
) -> None:
    message = Message(from_user="kai", to_user="eric:ab12", body="hi")
    await relay.deliver(message)
    await relay.deliver(message)
    assert len(await relay.fetch("eric:ab12")) == 1


async def test_a_broadcast_lands_in_the_user_inbox(relay: LocalRelay) -> None:
    await relay.deliver(Message(from_user="kai", to_user="eric", body="hi"))
    assert [m.body for m in await relay.fetch_user_inbox("eric")] == ["hi"]


async def test_a_marked_message_is_no_longer_unread(relay: LocalRelay) -> None:
    message = Message(from_user="kai", to_user="eric:ab12", body="hi")
    await relay.deliver(message)
    await relay.mark_read("eric:ab12", [message.id])
    assert await relay.fetch("eric:ab12") == []


async def test_a_marked_broadcast_is_no_longer_unread(relay: LocalRelay) -> None:
    message = Message(from_user="kai", to_user="eric", body="hi")
    await relay.deliver(message)
    await relay.mark_read_user_inbox("eric", [message.id])
    assert await relay.fetch_user_inbox("eric") == []


async def test_a_line_this_version_cannot_parse_survives_a_mark(
    relay: LocalRelay, tmp_path: Path
) -> None:
    message = Message(from_user="kai", to_user="eric:ab12", body="hi")
    await relay.deliver(message)
    path = tmp_path / "inbox-eric-ab12.jsonl"
    path.write_text('{"from_a_newer_biff": true}\n' + path.read_text())
    await relay.mark_read("eric:ab12", [message.id])
    assert path.read_text().splitlines()[0] == '{"from_a_newer_biff": true}'


async def test_the_unread_count_adds_both_inboxes(relay: LocalRelay) -> None:
    await relay.deliver(Message(from_user="kai", to_user="eric:ab12", body="a"))
    await relay.deliver(Message(from_user="kai", to_user="eric", body="b"))
    assert (await relay.get_unread_summary("eric:ab12")).count == 2


async def test_the_high_water_rises_with_each_arrival(relay: LocalRelay) -> None:
    assert await relay.inbox_high_water("eric:ab12") == 0
    await relay.deliver(Message(from_user="kai", to_user="eric:ab12", body="a"))
    await relay.deliver(Message(from_user="kai", to_user="eric", body="b"))
    assert await relay.inbox_high_water("eric:ab12") == 2
