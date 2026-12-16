"""The relay's pokes for a session, turned into wakes of its poll."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Self, cast, final

from biff.daemon.domain.wakes import Wakes
from biff.wire.talk_types import TalkNotification

if TYPE_CHECKING:
    from biff.daemon.operations.talk_feed import TalkMessage

__all__ = ["WakePokes"]


@final
class WakePokes:
    """Pokes the session's :class:`Wakes` for each arrival the relay announces."""

    __slots__ = ("_wakes",)

    _wakes: Wakes

    def __new__(cls) -> Self:
        """Create pokes over a fresh set of wake flags."""
        self = super().__new__(cls)
        self._wakes = Wakes()
        return self

    @property
    def wakes(self) -> Wakes:
        """The wake flags these pokes set."""
        return self._wakes

    async def on_poke(self, _msg: TalkMessage) -> None:
        """Wake the poll for a payload-less frame: broadcast mail or a wall."""
        self._wakes.poke()

    async def on_talk(self, msg: TalkMessage) -> None:
        """Wake the poll for a frame without a talk type: mail for the session."""
        try:
            raw: object = json.loads(msg.data)
        except ValueError:
            self._wakes.poke()  # a bare wake, as the relay once sent
            return
        if not isinstance(raw, dict):
            self._wakes.poke()
            return
        pairs = cast("dict[object, object]", raw).items()
        frame: dict[str, object] = {str(k): v for k, v in pairs}
        if TalkNotification.from_payload(frame).is_wake_poke:
            self._wakes.poke()
