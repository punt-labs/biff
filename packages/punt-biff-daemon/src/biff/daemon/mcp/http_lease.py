"""Keep HTTP conversations alive between requests without sharing request state."""

from __future__ import annotations

import asyncio
from contextvars import Context
from dataclasses import dataclass, field, replace
from functools import partial
from typing import TYPE_CHECKING

from biff.wire._stdlib import effective_marker

if TYPE_CHECKING:
    from pathlib import Path

    from biff.client.held_reply import HeldReply
    from biff.daemon.operations.attachment import Attachment
    from biff.daemon.operations.core import DaemonCore
    from biff.wire.frame_client import Hello

_IDLE_SECONDS = 300.0
_CAPACITY = 256
_MARKER_SECONDS = 5.0
type _Key = tuple[str, str]


@dataclass(frozen=True, slots=True)
class _Lease:
    attachment: Attachment
    root: Path | None
    expires: float
    timer: asyncio.TimerHandle
    pending: HeldReply | None


@dataclass(frozen=True, slots=True)
class HttpLeases:
    """Own one renewable attachment per session and run on a daemon listener.

    Every request must still pass the normal session table checks. Only after it
    succeeds do we transfer its attachment here, before releasing the previous
    one. Thus in-flight calls own independent connections and the last client
    never detaches between consecutive POSTs.
    """

    core: DaemonCore
    _held: dict[_Key, _Lease] = field(default_factory=dict[_Key, _Lease])

    def renew(
        self,
        hello: Hello,
        root: Path | None,
        attachment: Attachment,
        pending: HeldReply | None,
    ) -> None:
        """Retain the successful exchange, evicting the least recently used hold."""
        key = hello.session_id, hello.main_agent_id
        previous = self._held.get(key)
        if previous is not None:
            if pending is None:
                pending = previous.pending
            self._release(key)
        elif len(self._held) >= _CAPACITY:
            self._release(next(iter(self._held)))
        release = partial(self._release, key)
        attachment.on_replaced(release)
        attachment.on_ended(release)
        expires = asyncio.get_running_loop().time() + _IDLE_SECONDS
        self._held[key] = _Lease(
            attachment, root, expires, self._timer(key, expires), pending
        )

    async def confirm(self, hello: Hello, attachment: Attachment) -> None:
        """Confirm a completed read only on the same run's next identified tool."""
        key = hello.session_id, hello.main_agent_id
        lease = self._held.get(key)
        if (
            lease is None
            or lease.pending is None
            or lease.attachment.session is not attachment.session
        ):
            return
        self._held[key] = replace(lease, pending=None)
        async with asyncio.timeout(self.core.request_timeout):
            await lease.pending.confirm()

    def disabled(self, root: Path | None) -> None:
        """Drop every HTTP hold in a checkout that was just disabled."""
        if root is not None:
            for key, lease in tuple(self._held.items()):
                if lease.root == root:
                    self._release(key)

    def _release(self, key: _Key) -> None:
        lease = self._held.pop(key, None)
        if lease is not None:
            lease.timer.cancel()
            self.core.sessions.release(lease.attachment)

    def _timer(self, key: _Key, expires: float) -> asyncio.TimerHandle:
        loop = asyncio.get_running_loop()
        deadline = min(expires, loop.time() + _MARKER_SECONDS)
        return loop.call_at(deadline, self._check, key, context=Context())

    def _check(self, key: _Key) -> None:
        lease = self._held[key]
        try:
            enabled = lease.root is None or effective_marker(lease.root)[0]
        except OSError:
            enabled = False
        if not enabled or asyncio.get_running_loop().time() >= lease.expires:
            self._release(key)
            return
        self._held[key] = replace(lease, timer=self._timer(key, lease.expires))
