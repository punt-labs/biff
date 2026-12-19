"""Bounded retry history shared by connections of the same session and run."""

from __future__ import annotations

import asyncio
import hashlib
import json
import secrets
from dataclasses import dataclass
from time import monotonic
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from collections.abc import Callable

    from biff.daemon.operations.attachment import Attachment
    from biff.wire.frame_reply import Reply

type Owner = tuple[object, str]
type Key = tuple[Owner, str]
_LIMIT = 1024
_WINDOW = 300.0
_MAX_KEYS = 262_144


@dataclass(frozen=True, slots=True)
class Job:
    """A duplicate call shares the task, even before the original finishes."""

    job_id: str
    digest: bytes
    task: asyncio.Task[Reply]
    started: float
    request_id: int

    def receipt(self) -> dict[str, str | int]:
        """Tell a retrying client which original response to expect."""
        return {"job_id": self.job_id, "request_id": self.request_id}


@final
class Jobs:
    """Keep a retry window without retaining a client's plaintext request."""

    __slots__ = ("_keys", "_recent", "_retired")

    _recent: dict[Key, Job]
    _keys: dict[str, Key]
    _retired: set[Key]

    def __new__(cls) -> Self:
        """Start with no jobs from previous daemon instances."""
        self = super().__new__(cls)
        self._recent = {}
        self._keys = {}
        self._retired = set()
        return self

    @staticmethod
    def owner(attachment: Attachment) -> Owner:
        """Keep jobs private to a single incarnation of the session."""
        return attachment.session.life, attachment.session.run

    def start(
        self,
        key: Key,
        request_id: int,
        intent: object,
        submit: Callable[[], asyncio.Task[Reply]],
    ) -> Job:
        """Reserve before yielding; reject reuse with a different operation.

        Raises:
            LookupError: The response expired; never dispatch the same key again.
            ValueError: The key describes a different operation.
            BufferError: The daemon cannot safely retain another reservation.
        """
        self._expire()
        if key in self._retired:
            raise LookupError("expired request key")
        payload = json.dumps(intent, sort_keys=True)
        digest = hashlib.sha256(payload.encode()).digest()
        if existing := self._recent.get(key):
            return self._replay(existing, digest)
        self._require_capacity()
        job = Job(secrets.token_urlsafe(24), digest, submit(), monotonic(), request_id)
        self._recent[key] = job
        self._keys[job.job_id] = key
        return job

    def _require_capacity(self) -> None:
        # Do not evict an unexpired receipt to accept a new write. Doing so
        # would let an ambiguous retry send the same message twice.
        if len(self._recent) >= _LIMIT or len(self._retired) >= _MAX_KEYS:
            raise BufferError("retry history full")

    @staticmethod
    def _replay(existing: Job, digest: bytes) -> Job:
        if existing.digest != digest:
            raise ValueError("request id already used for another operation")
        return existing

    def lookup(self, owner: Owner, job_id: str) -> Job | None:
        """Do not reveal whether another session owns this job."""
        self._expire()
        key = self._keys.get(job_id)
        return self._recent.get(key) if key and key[0] == owner else None

    def _expire(self) -> None:
        cutoff = monotonic() - _WINDOW
        for key, job in tuple(self._recent.items()):
            if job.started > cutoff:
                break
            if job.task.done():
                self._retired.add(key)
                del self._recent[key]
                del self._keys[job.job_id]

    async def close(self) -> None:
        """Join outstanding tasks before the daemon gives its mail back."""
        tasks = [job.task for job in self._recent.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._recent.clear()
        self._keys.clear()
        self._retired.clear()
