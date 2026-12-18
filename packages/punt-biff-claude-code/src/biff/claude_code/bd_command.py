"""Decide from its tokens whether a shell command moves a bead to in progress."""

from __future__ import annotations

import re
import shlex
from itertools import pairwise
from pathlib import PurePosixPath
from typing import Self, final

__all__ = ["BdCommand"]

# Whole quoted strings and escapes are matched first so the separators inside
# them are not seen; an unterminated quote swallows the rest of the command.
_SEPARATOR = re.compile(
    r"""'[^']*'|"(?:\\.|[^"\\])*"|['"].*|\\.|(?P<sep>\n|;|&&|\|)""", re.DOTALL
)
_ENV_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
# Global flags of ``bd`` that take a value (``bd --help``).
_VALUE_FLAGS = frozenset({"--actor", "--db", "-C", "--directory", "--dolt-auto-commit"})


@final
class BdCommand:
    """A shell command line, split into its segments, asked whether it claims a bead."""

    __slots__ = ("_segments",)

    _segments: tuple[str, ...]

    def __new__(cls, command: str) -> Self:
        """Split *command* at the separators that lie outside quotes."""
        self = super().__new__(cls)
        start = 0
        segments: list[str] = []
        for match in _SEPARATOR.finditer(command):
            if match.group("sep") is not None:
                segments.append(command[start : match.start()])
                start = match.end()
        segments.append(command[start:])
        self._segments = tuple(segments)
        return self

    @classmethod
    def claimed_by(cls, command: str) -> bool:
        """Return whether *command* moves a bead in progress; a ``ClaimRule`` test."""
        return cls(command).claims()

    def claims(self) -> bool:
        """Return whether a ``bd update`` in the command puts an issue in progress."""
        return any(self._claims(segment) for segment in self._segments)

    def _claims(self, segment: str) -> bool:
        try:
            tokens = shlex.split(segment)
        except ValueError:
            return False
        return self._is_claim(self._update_args(tokens))

    @staticmethod
    def _update_args(tokens: list[str]) -> tuple[str, ...]:
        """Return the tokens after ``bd update``, or none when it is not one."""
        i = 0
        while i < len(tokens) and _ENV_ASSIGNMENT.match(tokens[i]):
            i += 1
        if i >= len(tokens) or PurePosixPath(tokens[i]).name != "bd":
            return ()
        i += 1
        while i < len(tokens) and tokens[i].startswith("-"):
            i += 2 if tokens[i] in _VALUE_FLAGS else 1
        if i >= len(tokens) or tokens[i] != "update":
            return ()
        return tuple(tokens[i + 1 :])

    @staticmethod
    def _is_claim(args: tuple[str, ...]) -> bool:
        if "--claim" in args or "--status=in_progress" in args:
            return True
        return any(
            flag in {"--status", "-s"} and value == "in_progress"
            for flag, value in pairwise(args)
        )
