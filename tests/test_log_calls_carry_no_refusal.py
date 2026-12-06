"""Every logging call that prints a traceback is safe against a biffd refusal."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import final

import pytest

SRC = Path(__file__).resolve().parent.parent / "src" / "biff"

# biffd's own log belongs to the user running biffd, so it may carry a refusal
# in full.
_DAEMON_PREFIX = "daemon/"

_LOGGER_NAMES = ("logger", "_logger", "log", "_log")

# Traceback arguments that cannot carry a refusal: no traceback, or one that
# ``UnloggableError.traceable`` or an account's ``trace`` already withheld.
_SAFE = ("False", "None")

# (path under src/biff, the exc_info expression, or "exception()" for a
# ``.exception(...)`` call) -> why a refusal cannot reach that log call.
_ALLOWED: dict[tuple[str, str], str] = {
    ("server/app.py", "trace"): "trace is the account's, None for a refusal",
    ("_stdlib.py", "True"): "the git subprocess runs in this process only",
    ("nats_inbox_fetch.py", "exception()"): "a NATS relay, not biffd",
    ("nats_relay.py", "True"): "a NATS relay, not biffd",
    ("relay.py", "True"): "a local sessions file, not biffd",
    ("repl_readline.py", "True"): "a local history file",
    ("cli_session.py", "True"): "a NATS relay heartbeat and close, not biffd",
    ("client/host.py", "True"): "starting biffd asks it nothing",
    ("commands/talk_read.py", "exception()"): "sends over a relay, not biffd",
    ("commands/_messaging.py", "True"): "delivery over a relay, not biffd",
    ("_enablement_rollback/undo.py", "exception()"): "restores local files",
    ("integration/vox.py", "True"): "talks to the vox process, not biffd",
    ("integration/vox.py", "failure"): "a vox drain failure, not biffd",
    ("plugins/claude_code/plugin_root.py", "True"): "reads a local file",
    ("plugins/claude_code/managed_sources.py", "True"): "reads local files",
    ("plugins/claude_code/warning_claim.py", "True"): "a local marker file",
    ("plugins/claude_code/startup_warning.py", "True"): "local policy checks",
    ("plugins/claude_code/session_output.py", "True"): "local policy checks",
    ("plugins/claude_code/unread_file.py", "True"): "writes a local file",
    ("plugins/claude_code/hook.py", "True"): "the plan gate reads a local marker",
    ("server/tool_list_send.py", "True"): "sends to the MCP client",
    ("server/channel_check.py", "True"): "sends to the MCP client",
    ("server/channel_emitter.py", "True"): "sends to the MCP client",
    ("server/background_work.py", "True"): "keeps the MCP client, asks no one",
}


@final
class _Site:
    """One logging call that asks for a traceback."""

    __slots__ = ("_expr", "_line", "_path")

    _path: str
    _line: int
    _expr: str

    def __new__(cls, path: str, line: int, expr: str) -> _Site:
        self = super().__new__(cls)
        self._path = path
        self._line = line
        self._expr = expr
        return self

    @property
    def key(self) -> tuple[str, str]:
        return (self._path, self._expr)

    @property
    def is_allowed_by_the_daemon(self) -> bool:
        return self._path.startswith(_DAEMON_PREFIX)

    @property
    def is_safe(self) -> bool:
        return (
            self._expr in _SAFE
            or self._expr.startswith("UnloggableError.traceable(")
            or self._expr.endswith(".trace")
        )

    def __str__(self) -> str:
        return f"{self._path}:{self._line} exc_info={self._expr}"


def _is_log_exception(call: ast.Call) -> bool:
    func = call.func
    return (
        isinstance(func, ast.Attribute)
        and func.attr == "exception"
        and bool(call.args)
        and ast.unparse(func.value).split(".")[-1] in _LOGGER_NAMES
    )


def _sites_in(relative: str, source: str) -> list[_Site]:
    sites: list[_Site] = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        if _is_log_exception(node):
            sites.append(_Site(relative, node.lineno, "exception()"))
            continue
        sites.extend(
            _Site(relative, node.lineno, ast.unparse(keyword.value))
            for keyword in node.keywords
            if keyword.arg == "exc_info"
        )
    return sites


def _all_sites() -> list[_Site]:
    return [
        site
        for path in sorted(SRC.rglob("*.py"))
        for site in _sites_in(
            path.relative_to(SRC).as_posix(), path.read_text(encoding="utf-8")
        )
    ]


def test_every_traceback_in_a_log_is_safe_against_a_biffd_refusal() -> None:
    """Fail on any ``exc_info=`` or ``.exception(...)`` log call that can print one.

    Walks every module under ``src/biff``.  A logging call that asks for a
    traceback passes when its ``exc_info`` is ``False``, ``None``,
    ``UnloggableError.traceable(...)`` or an account's ``.trace``; when it is
    in ``biff/daemon/``, biffd's own log; or when ``_ALLOWED`` names its file
    and expression with the reason a refusal cannot reach it.  Anything else
    prints every message in the exception chain, which can name another user.
    """
    unsafe = [
        site
        for site in _all_sites()
        if not site.is_safe
        and not site.is_allowed_by_the_daemon
        and site.key not in _ALLOWED
    ]

    assert [str(site) for site in unsafe] == []


def test_every_allowance_still_names_a_log_call() -> None:
    """An allowance whose log call is gone is removed, so the list stays honest."""
    live = {site.key for site in _all_sites()}

    assert sorted(set(_ALLOWED) - live) == []


@pytest.mark.parametrize(
    ("source", "found"),
    [
        ("logger.warning('x', exc_info=True)", ["True"]),
        ("logger.exception('x')", ["exception()"]),
        ("self._log.log(1, 'x', exc_info=exc)", ["exc"]),
        ("task.exception()", []),
        ("logger.warning('x')", []),
    ],
)
def test_the_scan_sees_the_calls_it_claims_to(source: str, found: list[str]) -> None:
    assert [site.key[1] for site in _sites_in("m.py", source)] == found
