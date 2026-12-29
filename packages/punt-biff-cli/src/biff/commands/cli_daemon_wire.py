"""What biffd answers a command with, read strictly and refused clearly."""

from __future__ import annotations

from typing import Self, final

from pydantic import BaseModel, ConfigDict, JsonValue, ValidationError

from biff.wire.command_result import CommandResult
from biff.wire.unreadable_reply import UnreadableReplyError

__all__ = ["WireResult"]

_UNREADABLE = "biffd sent a reply this biff cannot read; run: biff daemon restart"


@final
class WireResult(BaseModel):
    """The ``{data, error, text, more}`` result of one command.

    biffd sends ``data``, ``error`` and ``text`` with every result. It can
    include a page count and an identifier for a held talk batch.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    data: JsonValue
    error: bool
    text: str
    batch_id: str | None = None
    more: int = 0
    """Mail left after a ``read``; biffd leaves it out when none is left."""

    @classmethod
    def parse(cls, raw: JsonValue) -> Self:
        """Return *raw* as a result.

        Raises:
            UnreadableReplyError: *raw* lacks a field every reply has.
        """
        try:
            return cls.model_validate(raw)
        except ValidationError as exc:
            raise UnreadableReplyError(_UNREADABLE) from exc

    def command_result(self) -> CommandResult:
        """Return what the command prints, saying when mail is left to read."""
        if self.more <= 0:
            return CommandResult(text=self.text, json_data=self.data, error=self.error)
        if self.batch_id is not None:
            return CommandResult(
                text=(
                    f"{self.text}\n{self.more} more pages; "
                    "run biff session talk-read again"
                ),
                json_data=self.data,
                error=self.error,
            )
        return CommandResult(
            text=f"{self.text}\n{self.more} more unread; run biff read again",
            json_data={"messages": self.data, "more": self.more},
            error=self.error,
        )
