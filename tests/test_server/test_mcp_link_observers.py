"""The looking connections of an McpLink: one open at a time, none left behind."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast

import pytest

from biff.client.connection import DaemonClient
from biff.client.errors import ConnectionLostError
from biff.client.identity import ClientIdentity
from biff.server.mcp_link import McpLink

if TYPE_CHECKING:
    from pydantic import JsonValue


class _Looker:
    """A connection whose requests wait for a gate, then fail or answer."""

    def __init__(self, gates: list[asyncio.Event], *, fails: bool) -> None:
        self.gates = gates
        self.fails = fails
        self.closed = False
        self.requests = 0

    async def request(self, method: str, **_params: JsonValue) -> JsonValue:
        gate = self.gates[self.requests]
        self.requests += 1
        await gate.wait()
        if self.fails:
            msg = "biffd closed the connection"
            raise ConnectionLostError(msg)
        return {"data": None, "error": False, "text": method}

    async def close(self) -> None:
        self.closed = True


class _Biffd:
    """Hands out the connections a link opens, and remembers them."""

    def __init__(self, *lookers: _Looker) -> None:
        self._lookers = list(lookers)
        self.opened: list[tuple[str, _Looker]] = []

    async def connect(self, identity: ClientIdentity) -> DaemonClient:
        looker = self._lookers[len(self.opened)]
        self.opened.append((identity.session_id, looker))
        return cast("DaemonClient", looker)


def _link(biffd: _Biffd) -> McpLink:
    return McpLink(user="kai", cwd="/w", connect=biffd.connect)


async def test_a_late_failing_look_does_not_orphan_its_replacement() -> None:
    first_gates = [asyncio.Event(), asyncio.Event()]
    first = _Looker(first_gates, fails=True)
    open_gate = asyncio.Event()
    open_gate.set()
    second = _Looker([open_gate, open_gate], fails=False)
    biffd = _Biffd(first, second)
    link = _link(biffd)
    a = asyncio.create_task(link.look("s1", "arrivals"))
    b = asyncio.create_task(link.look("s1", "arrivals"))
    await asyncio.sleep(0.05)  # both wait on the first connection

    first_gates[0].set()  # a fails, and the connection goes
    with pytest.raises(ConnectionLostError):
        await a
    await link.look("s1", "arrivals")  # opens the second
    first_gates[1].set()  # b fails on the first, late
    with pytest.raises(ConnectionLostError):
        await b
    await link.look("s1", "arrivals")  # must reuse the second, not open a third

    assert (len(biffd.opened), first.closed, second.closed) == (2, True, False)


async def test_a_look_for_another_session_closes_the_looks_of_the_last() -> None:
    open_gate = asyncio.Event()
    open_gate.set()
    one = _Looker([open_gate, open_gate], fails=False)
    two = _Looker([open_gate], fails=False)
    link = _link(_Biffd(one, two))

    await link.look("s1", "arrivals")
    await link.look("s2", "arrivals")

    assert (one.closed, two.closed) == (True, False)


async def test_a_look_opening_as_the_link_closes_is_closed_not_kept() -> None:
    gate = asyncio.Event()
    gate.set()
    looker = _Looker([gate], fails=False)
    release = asyncio.Event()

    async def slow_connect(identity: ClientIdentity) -> DaemonClient:
        del identity
        await release.wait()
        return cast("DaemonClient", looker)

    link = McpLink(user="kai", cwd="/w", connect=slow_connect)
    looking = asyncio.create_task(link.look("s1", "arrivals"))
    await asyncio.sleep(0.05)  # the connection is being opened

    closing = asyncio.create_task(link.close())
    release.set()
    await closing
    with pytest.raises(ConnectionError, match="closed"):
        await looking

    assert looker.closed


async def test_a_look_queued_behind_an_opening_one_does_not_reopen_after_a_close() -> (
    None
):
    gate = asyncio.Event()
    open_gate = asyncio.Event()
    open_gate.set()
    looker = _Looker([open_gate, open_gate], fails=False)
    opened: list[str] = []

    async def slow_connect(identity: ClientIdentity) -> DaemonClient:
        opened.append(identity.session_id)
        await gate.wait()
        return cast("DaemonClient", looker)

    link = McpLink(user="kai", cwd="/w", connect=slow_connect)
    first = asyncio.create_task(link.look("s1", "arrivals"))
    second = asyncio.create_task(link.look("s1", "arrivals"))
    await asyncio.sleep(0.05)  # the first is opening; the second waits its turn

    closing = asyncio.create_task(link.close())
    gate.set()
    await closing
    outcomes = await asyncio.gather(first, second, return_exceptions=True)

    assert (len(opened), looker.closed) == (1, True)
    assert all(isinstance(o, ConnectionError) for o in outcomes)
