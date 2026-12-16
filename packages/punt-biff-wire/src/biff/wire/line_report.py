"""What became of one line a session sent: the report biffd gives a client."""

from __future__ import annotations

from typing import Literal, final

from biff.wire.talk_wire import Wire

__all__ = ["LineOutcome", "LineReport"]

type LineOutcome = Literal["sent", "not_sent", "maybe_sent"]


@final
class LineReport(Wire):
    """What became of one line this session sent, or meant to send, to a partner.

    ``sent``: the relay took it.  ``not_sent``: it never left, because the talk
    ended or the relay refused it after the talk ended.  ``maybe_sent``: its
    publish was cut off, so the relay may have taken it; it is not sent again.
    """

    line: str
    partner: str
    outcome: LineOutcome
