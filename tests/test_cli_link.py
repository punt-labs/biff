"""A standing link reads biffd's replies whole, and names one it cannot read."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, cast

import pytest

from biff.cli.link import DaemonLink
from biff.wire.unreadable_reply import UnreadableReplyError

if TYPE_CHECKING:
    from biff.client.connection import DaemonClient


class _Client:
    """A connection whose one reply, to *method*, carries the given data."""

    data: object
    method: str
    text: str

    def __new__(cls, data: object, method: str, text: str) -> Self:
        self = super().__new__(cls)
        self.data = data
        self.method = method
        self.text = text
        return self

    async def request(self, method: str, **_params: object) -> object:
        assert method == self.method
        return {"data": self.data, "error": False, "text": self.text}


def _link(data: object, method: str = "status", text: str = "") -> DaemonLink:
    return DaemonLink(cast("DaemonClient", _Client(data, method, text)))


async def test_a_status_reply_is_read_as_sent() -> None:
    status = {"user": "kai", "tty_name": "tty1", "unread": 0}

    assert await _link(status).status() == status


@pytest.mark.parametrize("data", [None, [], "kai"])
async def test_a_status_reply_that_is_not_a_record_is_refused(data: object) -> None:
    """biffd always sends a record; anything else must not pass as an empty one."""
    with pytest.raises(UnreadableReplyError, match="status"):
        await _link(data).status()


async def test_a_talk_reading_it_cannot_read_still_names_the_lines_biffd_took() -> None:
    """biffd drained the partner's lines into the text; the refusal carries them."""
    line = '▶ "eric:tty2": deploy is blocked'
    link = _link({"lines": [line]}, method="talk_read", text=line)
    with pytest.raises(UnreadableReplyError) as caught:
        await link.talk_read()
    assert "biff daemon restart" in str(caught.value)
    assert line in str(caught.value)
