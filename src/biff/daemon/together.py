"""Requests that do not depend on one another, run at once."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from collections.abc import Awaitable

__all__ = ["Together"]


@final
class Together:
    """Requests that do not depend on one another, to be run at once.

    On a relay 700 ms away every request in a row costs about a second, so the
    caller waits for the slowest of them instead of the sum.
    """

    __slots__ = ("_work",)

    _work: tuple[Awaitable[None], ...]

    def __new__(cls, *work: Awaitable[None]) -> Self:
        """Collect the *work* to run."""
        self = super().__new__(cls)
        self._work = work
        return self

    async def run(self) -> None:
        """Run all of the work at once; raise the first error, in argument order.

        Every request finishes before an error is raised, so none is left
        running behind the caller, and the error that is raised does not depend
        on which request failed first in time.
        """
        outcomes = await asyncio.gather(*self._work, return_exceptions=True)
        for outcome in outcomes:
            if isinstance(outcome, BaseException):
                raise outcome
