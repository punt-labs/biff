"""The connections a link looks through: one per session, none left attached."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Self, final

from biff.client.errors import ConnectionLostError

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from pydantic import JsonValue

    from biff.client.connection_port import DaemonConnection

__all__ = ["McpLooks"]


@final
class McpLooks:
    """Read-only requests on connections that are not the tools' own.

    biffd counts mail read at the session's next request on a connection, so a look
    on the tools' connection would confirm a read the process may still lose.  Each
    look goes on a connection of its own, kept for the next look of the same session.
    An open connection is an attachment, and biffd neither expires nor hangs up a
    session that has one, so a look for another session, a release and a close all
    close what they leave.
    """

    __slots__ = ("_clients", "_closed", "_generation", "_lock", "_open")

    _open: Callable[[str], Awaitable[DaemonConnection]]
    _clients: dict[str, DaemonConnection]
    _generation: int
    _closed: bool
    _lock: asyncio.Lock

    def __new__(
        cls, open_session: Callable[[str], Awaitable[DaemonConnection]]
    ) -> Self:
        """Look through the connections *open_session* opens."""
        self = super().__new__(cls)
        self._open = open_session
        self._clients = {}
        self._generation = 0
        self._closed = False
        self._lock = asyncio.Lock()
        return self

    async def look(
        self, session_id: str, method: str, **params: JsonValue
    ) -> JsonValue:
        """Run *method* for *session_id* and return biffd's reply.

        Raises:
            ConnectionError: biffd is absent, cannot start, or the link closed
                while the connection was opening.
            DaemonError: biffd refused the request.
        """
        async with self._lock:
            if self._closed:  # closed while this look waited for its turn
                msg = "the link to biffd was closed"
                raise ConnectionError(msg)
            await self._close_all_but(session_id)
            client = self._clients.get(session_id)
            if client is None:
                generation = self._generation
                client = await self._open(session_id)
                if generation != self._generation:  # closed while it was opening
                    await client.close()
                    msg = "the link to biffd was closed"
                    raise ConnectionError(msg)
                self._clients[session_id] = client
        try:
            return await client.request(method, **params)
        except ConnectionLostError:
            if self._clients.get(session_id) is client:  # not one that replaced it
                del self._clients[session_id]
            await client.close()
            raise

    async def release(self, *, keep: str) -> None:
        """Open to looks again, and close the connections of every session but *keep*.

        A session that begins is what reopens a closed link to looking.
        """
        async with self._lock:
            self._closed = False
            await self._close_all_but(keep)

    async def close(self) -> None:
        """Close every connection, and any that is still opening."""
        self._generation += 1
        self._closed = True
        clients, self._clients = list(self._clients.values()), {}
        await asyncio.gather(*(c.close() for c in clients), return_exceptions=True)

    async def _close_all_but(self, keep: str) -> None:
        for other in [sid for sid in self._clients if sid != keep]:
            await self._clients.pop(other).close()
