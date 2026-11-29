"""What biffd's ``arrivals`` reply says: the snapshot, and where one is shown."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol, Self, cast, final

from pydantic import ValidationError

from biff.models import WallPost

__all__ = ["ArrivalsSnapshot", "SnapshotSink"]

logger = logging.getLogger(__name__)


class SnapshotSink(Protocol):
    """Where each snapshot biffd answers goes, to be shown."""

    def ticket(self) -> int:
        """Return the number of a request about to be made."""
        ...

    async def show(self, snapshot: ArrivalsSnapshot, ticket: int) -> None:
        """Show *snapshot*, unless one asked for after *ticket* was shown."""
        ...


@final
@dataclass(frozen=True, slots=True)
class ArrivalsSnapshot:
    """The reply to biffd's ``arrivals``: what is true of the session now."""

    mark: int
    unread: int
    wall: WallPost | None
    invites: tuple[tuple[str, str], ...]
    talk_pending: int
    talk_lines: int
    mesg_on: bool
    plan: str = ""
    phase: str = "idle"
    partner: str = ""
    partner_tty: str = ""

    @classmethod
    def of(cls, data: dict[str, object]) -> Self:
        """Return the snapshot *data*, the reply's ``data``, describes.

        Raises:
            ValueError: *data* is not an ``arrivals`` reply.
        """
        try:
            wall = cls._wall(data["wall"])
            invites = cast("list[dict[str, str]]", data["invites"])
            return cls(
                mark=int(cast("int", data["mark"])),
                unread=int(cast("int", data["unread"])),
                wall=wall,
                invites=tuple((i["from"], i["tty"]) for i in invites),
                talk_pending=int(cast("int", data["talk_pending"])),
                talk_lines=int(cast("int", data.get("talk_lines", 0))),
                mesg_on=bool(data.get("mesg", True)),
                plan=str(data.get("plan", "")),
                phase=str(data.get("phase", "idle")),
                partner=str(data.get("partner", "")),
                partner_tty=str(data.get("partner_tty", "")),
            )
        except (KeyError, TypeError) as exc:
            msg = f"biffd answered arrivals with {sorted(data)}"
            raise ValueError(msg) from exc

    @staticmethod
    def _wall(raw: object) -> WallPost | None:
        """Return the wall *raw* describes; a malformed one is logged and skipped."""
        if raw is None:
            return None
        try:
            return WallPost.model_validate(raw)
        except ValidationError:
            logger.warning("biffd sent a malformed wall; ignored", exc_info=True)
            return None
