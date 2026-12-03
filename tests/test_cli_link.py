"""A standing link reads biffd's replies whole, and names one it cannot read."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, cast

import pytest

from biff.cli_link import DaemonLink
from biff.unreadable_reply import UnreadableReplyError

if TYPE_CHECKING:
    from biff.client.connection import DaemonClient


class _Client:
    """A connection whose ``status`` reply carries the given data."""

    data: object

    def __new__(cls, data: object) -> Self:
        self = super().__new__(cls)
        self.data = data
        return self

    async def request(self, method: str, **_params: object) -> object:
        assert method == "status"
        return {"data": self.data, "error": False, "text": ""}


def _link(data: object) -> DaemonLink:
    return DaemonLink(cast("DaemonClient", _Client(data)))


async def test_a_status_reply_is_read_as_sent() -> None:
    status = {"user": "kai", "tty_name": "tty1", "unread": 0}

    assert await _link(status).status() == status


@pytest.mark.parametrize("data", [None, [], "kai"])
async def test_a_status_reply_that_is_not_a_record_is_refused(data: object) -> None:
    """biffd always sends a record; anything else must not pass as an empty one."""
    with pytest.raises(UnreadableReplyError, match="status"):
        await _link(data).status()
