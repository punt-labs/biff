"""Failures whose own words must not reach a log, and how to log them anyway."""

from __future__ import annotations

from typing import cast

__all__ = ["UnloggableError"]


class UnloggableError(Exception):
    """A failure whose message can name another user, so a log carries its code.

    biffd's refusals are the case: "session s belongs to private-login" must reach
    the person it is meant for, and no log.  A traceback prints every message in
    its chain, so a failure raised while one of these unwinds is unloggable too.
    """

    # Set by the subclass's constructor, before it is raised.
    _log_code: str

    @property
    def log_code(self) -> str:
        """The words a log may carry in place of this failure's message."""
        return self._log_code

    @staticmethod
    def found_in(exc: BaseException) -> UnloggableError | None:
        """Return the unloggable failure *exc* is, or was raised while unwinding.

        Walks ``__cause__`` and ``__context__``, and the members of an exception
        group, each link once: a traceback prints all of them.
        """
        seen: set[int] = set()
        pending: list[BaseException] = [exc]
        while pending:
            link = pending.pop()
            if id(link) in seen:
                continue
            seen.add(id(link))
            if isinstance(link, UnloggableError):
                return link
            pending.extend(UnloggableError._next_links(link))
        return None

    @staticmethod
    def _next_links(link: BaseException) -> list[BaseException]:
        """Return what a traceback of *link* prints next: cause, context, members."""
        links = [other for other in (link.__cause__, link.__context__) if other]
        if isinstance(link, BaseExceptionGroup):
            group = cast("BaseExceptionGroup[BaseException]", link)
            links.extend(group.exceptions)
        return links

    @staticmethod
    def loggable(exc: BaseException) -> str:
        """Say why *exc* ended a call, in words a log may carry.

        An unloggable failure, or one raised while it unwound, is given as its
        code; a failure made in this process is given in full.
        """
        if (found := UnloggableError.found_in(exc)) is not None:
            return found.log_code
        return f"{type(exc).__name__}: {exc}"

    @staticmethod
    def traceable(exc: BaseException) -> BaseException | None:
        """Return *exc* for a log's traceback, or ``None`` when its chain holds one."""
        return None if UnloggableError.found_in(exc) is not None else exc
