"""A client's content-free events subscription and local-only WebSocket dial."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, NamedTuple, Self, final, override

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake

from biff.client.errors import ConnectionLostError

if TYPE_CHECKING:
    from websockets.asyncio.client import ClientConnection

    from biff.client.rest.session import RestSession

__all__ = ["Notice", "NoticeStream", "SessionConnect"]


@final
class SessionConnect(connect):
    """Keep the handshake on the daemon's recorded loopback endpoint."""

    @override
    def process_redirect(self, exc: Exception) -> Exception:
        return exc


class Notice(NamedTuple):
    """The current unread count or one content-free notification."""

    seq: int
    kind: str
    data: dict[str, int] | None = None


@final
class NoticeStream:
    """Confirm a notice only after the consumer asks for the next one."""

    __slots__ = ("_last", "_socket")
    _socket: ClientConnection
    _last: int

    def __new__(cls, socket: ClientConnection) -> Self:
        """Start at the snapshot before the first numbered notice."""
        self = super().__new__(cls)
        self._socket = socket
        self._last = 0
        return self

    @classmethod
    async def open(
        cls, rest: RestSession, timeout: float, client_id: str | None = None
    ) -> Self:
        """Attach a separate notification stream to an authenticated connection."""
        try:
            return cls(
                await SessionConnect(
                    rest.events_url,
                    additional_headers=rest.event_headers(client_id),
                    open_timeout=timeout,
                    proxy=None,
                )
            )
        except (InvalidHandshake, OSError) as exc:
            raise ConnectionLostError("biffd rejected the events connection") from exc

    async def next_event(self) -> Notice:
        """Return one notice, suppressing repeats when an ack was lost."""
        try:
            while True:
                if self._last:
                    await self._socket.send(
                        json.dumps({"type": "ack", "seq": self._last})
                    )
                raw: object = json.loads(await self._socket.recv())
                match raw:
                    case {"type": "snapshot", "count": int(count)}:
                        return Notice(0, "unread", {"count": count})
                    case {"type": "notice", "seq": int(seq), "kind": str(kind)} if (
                        seq > 0
                    ):
                        if seq > self._last:
                            self._last = seq
                            return Notice(seq, kind)
                    case _:
                        raise ConnectionLostError("invalid event notice")
        except ConnectionClosed as exc:
            raise ConnectionLostError("biffd events connection closed") from exc
        except ValueError as exc:
            raise ConnectionLostError("invalid event JSON") from exc

    async def close(self) -> None:
        """End this watcher without consuming pending mail."""
        await self._socket.close()
