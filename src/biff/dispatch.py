"""Command line parser for the REPL.

:func:`parse` turns a command line into the :class:`Call` biffd runs by name::

    call = parse("write kai 'ready for review'")
    # Call(method="write", params={"to": "kai", "message": "ready for review"})

Uses :mod:`shlex` for shell-style argument splitting so quoted
strings work naturally.
"""

from __future__ import annotations

import re
import shlex
from collections.abc import Callable
from dataclasses import dataclass

from pydantic import JsonValue

from biff.wire.command_result import CommandResult

_DURATION_RE = re.compile(r"^\d+[mhd]$")

type Params = dict[str, JsonValue]
type Parser = Callable[[list[str]], Call | CommandResult]


@dataclass(frozen=True)
class Call:
    """A command biffd runs by name: the method and its wire params."""

    method: str
    params: Params


def _usage(text: str) -> CommandResult:
    return CommandResult(text=text, error=True)


def _who(args: list[str]) -> Call | CommandResult:
    return _usage("Usage: who") if args else Call("who", {})


def _finger(args: list[str]) -> Call | CommandResult:
    if len(args) != 1:
        return _usage("Usage: finger user")
    return Call("finger", {"user": args[0]})


def _write(args: list[str]) -> Call | CommandResult:
    if len(args) < 2:
        return _usage("Usage: write user message")
    return Call("write", {"to": args[0], "message": " ".join(args[1:])})


def _read(args: list[str]) -> Call | CommandResult:
    return _usage("Usage: read") if args else Call("read", {})


def _plan(args: list[str]) -> Call | CommandResult:
    if not args:
        return _usage("Usage: plan message | plan clear")
    return Call("plan", {"message": "" if args == ["clear"] else " ".join(args)})


def _last(args: list[str]) -> Call | CommandResult:
    user = ""
    count = 25
    seen_user = False
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--count":
            if i + 1 >= len(args):
                return _usage("Usage: last [--count N] [user]")
            try:
                count = int(args[i + 1])
            except ValueError:
                return _usage("--count must be a number")
            i += 2
        elif arg.startswith("-"):
            return _usage("Usage: last [--count N] [user]")
        else:
            if seen_user:
                return _usage("Usage: last [--count N] [user]")
            user = arg
            seen_user = True
            i += 1
    return Call("last", {"user": user, "count": count})


def _wall(args: list[str]) -> Call | CommandResult:
    if not args:
        return Call("wall", {"message": "", "duration": "", "clear": False})
    if args[0] == "clear":
        if len(args) > 1:
            return _usage("Usage: wall clear")
        return Call("wall", {"message": "", "duration": "", "clear": True})
    # If the last token looks like a duration (e.g., 30m, 2h, 1d),
    # treat it as the duration and join the rest as the message.
    duration = ""
    if len(args) > 1 and _DURATION_RE.fullmatch(args[-1]):
        duration = args[-1]
        args = args[:-1]
    return Call(
        "wall", {"message": " ".join(args), "duration": duration, "clear": False}
    )


def _mesg(args: list[str]) -> Call | CommandResult:
    if len(args) != 1:
        return _usage("Usage: mesg on|off|y|n")
    return Call("mesg", {"value": args[0]})


def _tty(args: list[str]) -> Call | CommandResult:
    if len(args) > 1:
        return _usage("Usage: tty [name]")
    return Call("tty", {"name": args[0] if args else ""})


def _status(args: list[str]) -> Call | CommandResult:
    return _usage("Usage: status") if args else Call("status", {})


_PARSERS: dict[str, Parser] = {
    "who": _who,
    "finger": _finger,
    "write": _write,
    "read": _read,
    "plan": _plan,
    "last": _last,
    "wall": _wall,
    "mesg": _mesg,
    "tty": _tty,
    "status": _status,
}


def available_commands() -> list[str]:
    """Return sorted list of available command names."""
    return sorted(_PARSERS)


def parse(line: str) -> Call | CommandResult | None:
    """Parse a command line into the call it names.

    Returns ``None`` for the ``exit``/``quit`` command (case-insensitive).
    Returns ``CommandResult(text="")`` for empty/whitespace input, and an error
    ``CommandResult`` for a line that is not a command or is misused.
    """
    line = line.strip()
    if not line:
        return CommandResult(text="")

    if line.lower() in ("exit", "quit"):
        return None

    try:
        tokens = shlex.split(line)
    except ValueError as exc:
        return CommandResult(text=f"Parse error: {exc}", error=True)

    if not tokens:
        return CommandResult(text="")

    cmd_name = tokens[0].lower()
    parser = _PARSERS.get(cmd_name)
    if parser is None:
        cmds = ", ".join(available_commands())
        return CommandResult(
            text=f"Unknown command: {cmd_name}. Available: {cmds}",
            error=True,
        )

    return parser(tokens[1:])
