"""The session at the other end of a talk."""

from __future__ import annotations

from dataclasses import dataclass
from typing import final

__all__ = ["TalkPeer"]


@final
@dataclass(frozen=True, slots=True)
class TalkPeer:
    """A talk partner: its user, its tty and its session key.

    When no talk is under way the peer names this session itself, so the
    fields are always present.
    """

    user: str
    tty: str
    key: str

    @property
    def display(self) -> str:
        """The address as ``user:tty``, or bare ``user`` when the tty is empty.

        The session-scoped form ``/who`` shows and ``talk user:tty`` resolves.
        """
        return ":".join(filter(None, (self.user, self.tty)))
