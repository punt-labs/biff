"""The talk objects biffd sends and a client reads: one definition for both ends."""

from __future__ import annotations

from typing import Literal, final

from pydantic import BaseModel, ConfigDict, Field

__all__ = ["Wire", "WireInvite", "WireMessage"]


class Wire(BaseModel):
    """A wire object, read for the fields its model names.

    One record answers several readers: a talk reply carries the standing, the
    notes and ``joined``, and ``TalkEnded`` reads only the notes.  So a field a
    model does not name is passed over; a field it names and biffd left out is
    refused.
    """

    model_config = ConfigDict(frozen=True, extra="ignore", populate_by_name=True)


@final
class WireMessage(Wire):
    """One line, or the hangup, that reached the session."""

    kind: Literal["message", "end"]
    label: str
    body: str


@final
class WireInvite(Wire):
    """Someone who wants to talk, and the command that accepts."""

    sender: str = Field(alias="from")
    tty: str
    label: str
    accept: str | None  # null: talk cannot address the sender, so nothing to run
    key: str  # the inviting session's key
