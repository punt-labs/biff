"""Decide from its tokens whether a shell command moves a bead to in progress."""

from __future__ import annotations

import re
import shlex
from itertools import zip_longest
from pathlib import PurePosixPath
from typing import Self, final

__all__ = ["BdCommand"]

# Whole quoted strings, escapes and comments are matched first so the
# separators inside them are not seen; an unterminated quote swallows the rest
# of the command.  A separator ends one command and starts the next: a list
# operator, a pipe, a background ``&``, or the edge of a subshell or command
# substitution.
_SEPARATOR = re.compile(
    r"""'[^']*'|"(?:\\.|[^"\\])*"|['"].*|\\.|(?<![^\s;&|()`])#[^\n]*"""
    r"""|(?P<sep>\n|;|&&?|\||\$?\(|\)|`)""",
    re.DOTALL,
)
# A here-document: the operator line, then body lines up to the delimiter line.
# The body is data for the command, never commands of its own.
_HEREDOC = re.compile(
    r"""((?<!<)<<-?(?!<)[ \t]*(['"]?)(\w+)\2[^\n]*)\n.*?^\t*\3[ \t]*$""",
    re.MULTILINE | re.DOTALL,
)
_ENV_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
# A status flag with its value attached: ``--status=x``, ``-s=x`` or ``-sx``.
_STATUS_ATTACHED = re.compile(r"(?:--status=|-s=?)(.+)")
# Words that may stand before a command without taking an argument of their own.
_PREFIX_WORDS = frozenset(
    {"!", "{", "if", "elif", "then", "else", "while", "until", "do"}
    | {"time", "nohup", "command", "exec", "sudo"}
)
# Global flags of ``bd`` that take a value (``bd --help``).
_VALUE_FLAGS = frozenset({"--actor", "--db", "-C", "--directory", "--dolt-auto-commit"})


@final
class BdCommand:
    """A shell command line, split into its segments, asked whether it claims a bead."""

    __slots__ = ("_segments",)

    _segments: tuple[str, ...]

    def __new__(cls, command: str) -> Self:
        """Split *command*, here-document bodies removed, at its unquoted separators."""
        self = super().__new__(cls)
        command = _HEREDOC.sub(r"\1", command)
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
            tokens = shlex.split(segment, comments=True)
        except ValueError:
            return False
        return self._is_claim(self._update_args(tokens))

    @staticmethod
    def _update_args(tokens: list[str]) -> tuple[str, ...]:
        """Return the tokens after ``bd update``, or none when it is not one."""
        i = BdCommand._command_start(tokens)
        if i >= len(tokens) or PurePosixPath(tokens[i]).name != "bd":
            return ()
        i += 1
        while i < len(tokens) and tokens[i].startswith("-"):
            i += 2 if tokens[i] in _VALUE_FLAGS else 1
        if i >= len(tokens) or tokens[i] != "update":
            return ()
        return tuple(tokens[i + 1 :])

    @staticmethod
    def _command_start(tokens: list[str]) -> int:
        """Return the index of the command word, past assignments and prefix words."""
        i = 0
        while i < len(tokens) and (
            tokens[i] in _PREFIX_WORDS or _ENV_ASSIGNMENT.match(tokens[i])
        ):
            i += 1
        return i

    @classmethod
    def _is_claim(cls, args: tuple[str, ...]) -> bool:
        return "--claim" in args or cls._status(args) == "in_progress"

    @staticmethod
    def _status(args: tuple[str, ...]) -> str:
        """Return the status the last ``--status``/``-s`` flag sets, or ``""``."""
        status = ""
        for flag, value in zip_longest(args, args[1:], fillvalue=""):
            if flag in {"--status", "-s"}:
                status = value
            elif attached := _STATUS_ATTACHED.fullmatch(flag):
                status = attached.group(1)
        return status
