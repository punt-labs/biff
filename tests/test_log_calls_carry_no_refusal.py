"""A log call cannot print a biffd refusal, by its traceback or its arguments.

The rule: no biff process outside biffd logs biffd's refusal text (a
``DaemonError``, or any ``UnloggableError``), whether in a traceback or in a
message argument.  ``UnloggableError.loggable`` and ``.traceable`` are how a log
says a failure without it.

What this scan enforces, for every module under ``src/biff`` outside
``biff/daemon/`` (biffd's own log may carry a refusal) and each site not named
in ``_ALLOWED`` by file, enclosing function and expression:

* a traceback request: ``exception(...)`` on any receiver that logs, ``exc_info=``
  of anything but ``False``, ``None``, ``UnloggableError.traceable(...)`` or the
  ``.trace`` of an ``BiffdRefusedError.account(...)`` binding, a ``**`` argument,
  and ``traceback.format_exc()``, ``sys.exc_info()`` and their kin in a message;
* a message argument (positional, ``msg=``, ``args=`` or ``extra=``) that uses a
  *held* exception other than through ``UnloggableError.loggable(...)``,
  ``RefusalError.place_of(...)``, ``DaemonCommand.words_of(...)``, ``type(...)``,
  or the ``.why`` of an account.

An exception is *held* in a function when it is bound by an ``except`` that names
a type that can carry a refusal; is a parameter annotated with an exception type,
or named ``cause``, ``exc``, ``error`` or ``failure`` with no annotation; is bound
from a ``.exception()`` call (``exc := task.exception()``); or is a name assigned
from an expression that uses a held exception (``text = str(exc)``, ``e2 = exc``,
``msg = f"... {exc}"``).  A logging call is a call of a logging method on a
receiver named like a logger, an alias of one (``w = logger.warning``,
``getattr(logger, "warning")``), or any receiver given a message.

What it cannot do: a static scan follows no value across functions.  A helper
that is handed a message built elsewhere, a failure stored on an object and
logged by another method, a ``functools.partial`` of a log method, and an
exception reached through a container are all invisible to it.
``tests/test_unloggable_log_sites.py`` drives real refusals through the real log
paths and is the second guard for those.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import final

import pytest

SRC = Path(__file__).resolve().parent.parent / "src" / "biff"

# biffd's own log belongs to the user running biffd, so it may carry a refusal
# in full.
_DAEMON_PREFIX = "daemon/"

_LOG_METHODS = frozenset(
    {"debug", "info", "warning", "warn", "error", "critical", "fatal", "exception"}
    | {"log"}
)

# Receivers whose logging methods are taken for logging calls whatever their
# arguments are.  Any other receiver is a logging call when it is called with a
# message, except ``exception``, which only counts with a literal message:
# ``task.exception()`` and ``future.exception(timeout)`` are not logging.
_LOGGER_NAMES = frozenset(
    {"logger", "_logger", "log", "_log", "logging", "LOGGER", "biff_log", "getLogger"}
)

# Traceback arguments that cannot carry a refusal: no traceback.
_SAFE = frozenset({"False", "None"})

# Exception types whose handler can be holding a biffd refusal.
_HANDLED_TYPES = frozenset(
    {
        "DaemonError",
        "ToolError",
        "Exception",
        "BaseException",
        "UnloggableError",
        "UnreadableReplyError",
        "BiffdRefusedError",
        "HandshakeRefusedError",
    }
)

# A parameter annotated with a type ending so is an exception that can arrive.
_EXCEPTION_SUFFIXES = ("Error", "Exception", "Failure", "FAILURES")

# A parameter with no annotation that is taken for an exception by its name.
_FAILURE_PARAMETERS = frozenset({"cause", "exc", "error", "failure"})

# Calls that turn an exception into words a log may carry.
_WORDS_OF_A_FAILURE = frozenset(
    {
        "UnloggableError.loggable",
        "RefusalError.place_of",
        "DaemonCommand.words_of",
        "TalkFrame.failure",
        "isinstance",
        "type",
    }
)

# Calls that print the failure being handled, with no name to follow.
_CURRENT_FAILURE = frozenset(
    {
        "traceback.format_exc",
        "traceback.format_exception",
        "traceback.format_exception_only",
        "traceback.format_tb",
        "traceback.format_stack",
        "format_exc",
        "format_exception",
        "sys.exc_info",
        "sys.exception",
    }
)

_ACCOUNT = "BiffdRefusedError.account"

type _Key = tuple[str, str, str]

# (path under src/biff, enclosing function qualname, expression) -> why a
# refusal cannot reach that log call.  The expression is ``exc_info=...`` of a
# traceback request, ``exception()``, ``**...`` of a spread argument, or
# ``message: ...`` of a message argument that names the caught exception.
_ALLOWED: dict[_Key, str] = {
    ("_enablement_rollback/undo.py", "UndoWrite.restore", "exception()"): (
        "restores local files"
    ),
    ("_stdlib.py", "get_repo_common_root", "exc_info=True"): (
        "the git subprocess runs in this process only"
    ),
    ("cli_session.py", "_heartbeat_loop", "exc_info=True"): (
        "a NATS relay heartbeat and close, not biffd"
    ),
    ("cli_session.py", "cli_session_host", "exc_info=True"): (
        "a NATS relay heartbeat and close, not biffd"
    ),
    ("client/host.py", "HostConnector._discover.work", "exc_info=True"): (
        "starting biffd asks it nothing"
    ),
    ("commands/_messaging.py", "deliver_with_retry", "exc_info=True"): (
        "delivery over a relay, not biffd"
    ),
    ("commands/talk_read.py", "TalkReadout.take", "exception()"): (
        "sends over a relay, not biffd"
    ),
    ("failure_log.py", "EpisodeLog.failed", "message: self._said(exc)"): (
        "_said gives the repr of a local failure, or the code of a refusal"
    ),
    ("integration/vox.py", "_probe_once_support", "exc_info=True"): (
        "talks to the vox process, not biffd"
    ),
    ("integration/vox.py", "_join_creations", "exc_info=True"): (
        "talks to the vox process, not biffd"
    ),
    ("integration/vox.py", "_creation_done", "exc_info=True"): (
        "talks to the vox process, not biffd"
    ),
    ("integration/vox.py", "_raise_first", "exc_info=failure"): (
        "talks to the vox process, not biffd"
    ),
    ("integration/vox.py", "_spawn", "exc_info=True"): (
        "talks to the vox process, not biffd"
    ),
    ("nats_inbox_fetch.py", "InboxFetch._refile", "exception()"): (
        "a NATS relay, not biffd"
    ),
    ("nats_relay.py", "NatsRelay._provision_wtmp", "exc_info=True"): (
        "a NATS relay, not biffd"
    ),
    ("nats_relay.py", "NatsRelay._cleanup_legacy_streams", "exc_info=True"): (
        "a NATS relay, not biffd"
    ),
    ("nats_relay.py", "NatsRelay.heartbeat", "exc_info=True"): (
        "a NATS relay, not biffd"
    ),
    ("nats_relay.py", "NatsRelay.discover_repos_for_org", "exc_info=True"): (
        "a NATS relay, not biffd"
    ),
    ("nats_relay.py", "NatsRelay._get_sessions_for_repo", "exc_info=True"): (
        "a NATS relay, not biffd"
    ),
    (
        "plugins/claude_code/_hook_cli.py",
        "HookAwareCli.invoke",
        "message: ForegroundHook.failure_location(exc)",
    ): ("failure_location gives the place, never the text"),
    (
        "plugins/claude_code/_hook_dispatch.py",
        "HookDispatch._run_detached",
        "message: ForegroundHook.failure_location(exc)",
    ): ("failure_location gives the place, never the text"),
    (
        "plugins/claude_code/_hook_foreground.py",
        "ForegroundHook.run",
        "message: cls.failure_location(exc)",
    ): ("failure_location gives the place, never the text"),
    ("plugins/claude_code/hook.py", "cc_pre_tool_use", "exc_info=True"): (
        "the plan gate reads a local marker"
    ),
    (
        "plugins/claude_code/managed_sources.py",
        "ManagedSources.plist",
        "exc_info=True",
    ): ("reads local files"),
    (
        "plugins/claude_code/managed_sources.py",
        "ManagedSources._drop_ins",
        "exc_info=True",
    ): ("reads local files"),
    (
        "plugins/claude_code/managed_sources.py",
        "ManagedSources._json",
        "exc_info=True",
    ): ("reads local files"),
    ("plugins/claude_code/plugin_root.py", "PluginRoot.name", "exc_info=True"): (
        "reads a local file"
    ),
    (
        "plugins/claude_code/session_output.py",
        "SessionOutput.warned",
        "exc_info=True",
    ): ("local policy checks"),
    (
        "plugins/claude_code/startup_warning.py",
        "StartupWarning.for_machine",
        "exc_info=True",
    ): ("local policy checks"),
    (
        "plugins/claude_code/startup_warning.py",
        "StartupWarning.add_to",
        "exc_info=True",
    ): ("local policy checks"),
    (
        "plugins/claude_code/startup_warning.py",
        "StartupWarning._closed",
        "exc_info=True",
    ): ("local policy checks"),
    ("plugins/claude_code/unread_file.py", "write_unread_file", "exc_info=True"): (
        "writes a local file"
    ),
    ("plugins/claude_code/warning_claim.py", "WarningClaim.take", "exc_info=True"): (
        "a local marker file"
    ),
    ("plugins/claude_code/warning_claim.py", "WarningClaim._prune", "exc_info=True"): (
        "a local marker file"
    ),
    ("relay.py", "LocalRelay._read_sessions", "exc_info=True"): (
        "a local sessions file, not biffd"
    ),
    ("repl_readline.py", "setup", "exc_info=True"): ("a local history file"),
    ("repl_readline.py", "setup._save_history", "exc_info=True"): (
        "a local history file"
    ),
    ("server/app.py", "_LiveSession._say_unanswered", "exc_info=trace"): (
        "trace is the account's, None for a refusal"
    ),
    ("server/background_work.py", "BackgroundWork._after", "exc_info=True"): (
        "keeps the MCP client, asks no one"
    ),
    ("server/channel_check.py", "ChannelCheck.send_owed", "exc_info=True"): (
        "sends to the MCP client"
    ),
    ("server/channel_emitter.py", "ChannelEmitter._send", "exc_info=True"): (
        "sends to the MCP client"
    ),
    ("server/channel_emitter.py", "ChannelEmitter._run_deferred", "exc_info=True"): (
        "sends to the MCP client"
    ),
    ("server/channel_emitter.py", "ChannelEmitter._read", "exc_info=True"): (
        "sends to the MCP client"
    ),
    ("server/tool_list_send.py", "ListChanged.publish", "exc_info=True"): (
        "sends to the MCP client"
    ),
    ("server/tool_list_send.py", "ListChanged.send", "exc_info=True"): (
        "sends to the MCP client"
    ),
}


@final
class _Site:
    """One logging call that can print a refusal."""

    __slots__ = ("_expr", "_line", "_path", "_qualname", "_safe")

    _path: str
    _qualname: str
    _line: int
    _expr: str
    _safe: bool

    def __new__(
        cls, path: str, qualname: str, line: int, expr: str, *, safe: bool
    ) -> _Site:
        self = super().__new__(cls)
        self._path = path
        self._qualname = qualname
        self._line = line
        self._expr = expr
        self._safe = safe
        return self

    @property
    def key(self) -> _Key:
        return (self._path, self._qualname, self._expr)

    @property
    def expr(self) -> str:
        return self._expr

    @property
    def is_unsafe(self) -> bool:
        """Whether nothing but the daemon's own log or ``_ALLOWED`` excuses it."""
        return not self._safe and not self._path.startswith(_DAEMON_PREFIX)

    def __str__(self) -> str:
        return f"{self._path}:{self._line} in {self._qualname}: {self._expr}"


def _terminal_names(node: ast.expr) -> set[str]:
    """Return the names an ``except`` clause, annotation or receiver ends in."""
    if isinstance(node, ast.Name):
        return {node.id}
    if isinstance(node, ast.Attribute):
        return {node.attr}
    if isinstance(node, ast.Tuple):
        return {name for element in node.elts for name in _terminal_names(element)}
    if isinstance(node, ast.BinOp):
        return _terminal_names(node.left) | _terminal_names(node.right)
    if isinstance(node, ast.Call):
        return _terminal_names(node.func)
    return set()


def _is_message(node: ast.expr) -> bool:
    """Whether *node* is text a log call would format: a string, f-string, ``%``."""
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str)
    if isinstance(node, ast.JoinedStr):
        return True
    return isinstance(node, ast.BinOp) and _is_message(node.left)


def _target_names(target: ast.expr) -> set[str]:
    """Return the plain names an assignment target binds."""
    if isinstance(target, ast.Name):
        return {target.id}
    if isinstance(target, ast.Tuple | ast.List):
        return {name for element in target.elts for name in _target_names(element)}
    return set()


def _bindings(node: ast.AST) -> tuple[ast.expr | None, set[str]]:
    """Return the value an assignment-like *node* binds, and the names it binds to."""
    if isinstance(node, ast.Assign):
        return node.value, {n for t in node.targets for n in _target_names(t)}
    if isinstance(node, ast.AnnAssign | ast.NamedExpr | ast.AugAssign):
        return node.value, _target_names(node.target)
    return None, set()


def _getattr_method(call: ast.Call) -> str | None:
    """Return the method ``getattr(<logger>, "method")`` names, ``?`` when unknown."""
    func = call.func
    if not (isinstance(func, ast.Name) and func.id == "getattr" and call.args):
        return None
    if len(call.args) < 2 or not (_terminal_names(call.args[0]) & _LOGGER_NAMES):
        return None
    name = call.args[1]
    if isinstance(name, ast.Constant) and isinstance(name.value, str):
        return name.value if name.value in _LOG_METHODS else None
    return "?"


def _method_alias(value: ast.expr) -> str | None:
    """Return the log method *value* is a bound reference to, else ``None``."""
    if isinstance(value, ast.Attribute):
        is_logger = bool(_terminal_names(value.value) & _LOGGER_NAMES)
        return value.attr if value.attr in _LOG_METHODS and is_logger else None
    return _getattr_method(value) if isinstance(value, ast.Call) else None


def _log_aliases(tree: ast.Module) -> dict[str, str]:
    """Return the names the module binds to a log method, with the method."""
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        value, _ = _bindings(node)
        method = _method_alias(value) if value is not None else None
        if method is None:
            continue
        targets = (
            node.targets
            if isinstance(node, ast.Assign)
            else [node.target]
            if isinstance(node, ast.AnnAssign | ast.NamedExpr)
            else []
        )
        for target in targets:
            aliases.update(dict.fromkeys(_terminal_names(target), method))
    return aliases


def _log_method(call: ast.Call, aliases: dict[str, str]) -> str | None:
    """Return the log method *call* calls, or ``None`` when it is not logging.

    A method of ``logging`` on a receiver named like a logger; an alias of one;
    ``getattr(logger, ...)(...)``; or a logging method name on any receiver called
    with a message.  ``task.exception()`` has no message, so it is not logging.
    """
    func = call.func
    if isinstance(func, ast.Call):
        return _getattr_method(func)
    if isinstance(func, ast.Name):
        return aliases.get(func.id)
    if not isinstance(func, ast.Attribute):
        return None
    if func.attr not in _LOG_METHODS:
        return aliases.get(func.attr)
    if _terminal_names(func.value) & _LOGGER_NAMES:
        return func.attr
    has_text = any(k.arg == "msg" for k in call.keywords) or bool(
        _message_arguments(call, func.attr)[:1]
        and _is_message(_message_arguments(call, func.attr)[0])
    )
    # ``future.exception(timeout)`` has an argument and is not logging.
    is_call_with_message = bool(call.args) and func.attr != "exception"
    return func.attr if has_text or is_call_with_message else None


def _message_arguments(call: ast.Call, method: str) -> list[ast.expr]:
    """Return what a log call formats: message, arguments, ``msg=``, ``extra=``."""
    skipped = 1 if method == "log" else 0
    keywords = [k.value for k in call.keywords if k.arg in ("msg", "args", "extra")]
    return [*call.args[skipped:], *keywords]


def _names_bound_from_account(func: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    """Return the names *func* itself binds from ``BiffdRefusedError.account(...)``."""
    bound: set[str] = set()
    pending: list[ast.AST] = list(func.body)
    while pending:
        node = pending.pop()
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            continue
        pending.extend(ast.iter_child_nodes(node))
        value, names = _bindings(node)
        if isinstance(value, ast.Call) and ast.unparse(value.func) == _ACCOUNT:
            bound |= names
    return bound


def _parameters_holding_a_failure(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
) -> set[str]:
    """Return the parameters of *func* that arrive as an exception.

    One annotated with an exception type, or named like one with no annotation.
    """
    arguments = func.args
    every = [
        *arguments.posonlyargs,
        *arguments.args,
        *arguments.kwonlyargs,
        *([arguments.vararg] if arguments.vararg else []),
    ]
    held: set[str] = set()
    for argument in every:
        if argument.annotation is None:
            if argument.arg in _FAILURE_PARAMETERS:
                held.add(argument.arg)
            continue
        names = _terminal_names(argument.annotation)
        if names & _HANDLED_TYPES or any(
            n.endswith(_EXCEPTION_SUFFIXES) for n in names
        ):
            held.add(argument.arg)
    return held


def _prints_current_failure(node: ast.expr) -> bool:
    """Whether evaluating *node* calls something that prints the failure in flight."""
    return any(
        isinstance(sub, ast.Call) and ast.unparse(sub.func) in _CURRENT_FAILURE
        for sub in ast.walk(node)
    )


def _exposes(node: ast.expr, name: str, accounts: set[str]) -> bool:
    """Whether evaluating *node* hands the held exception *name*'s words on.

    ``UnloggableError.loggable(exc)``, ``RefusalError.place_of(exc)``,
    ``type(exc)``, ``BiffdRefusedError.account(exc)`` and the ``.why`` of a name
    bound from it give words a log may carry.  Any other use of the name is a use
    of its text: bare, ``str()``, ``repr()``, ``!s``, ``exc.why``.
    """
    if isinstance(node, ast.Call):
        spelled = ast.unparse(node.func)
        if spelled in _WORDS_OF_A_FAILURE or spelled == _ACCOUNT:
            return False
    if (
        isinstance(node, ast.Attribute)
        and node.attr == "why"
        and isinstance(node.value, ast.Name)
        and node.value.id in accounts
    ):
        return False
    if isinstance(node, ast.Name):
        return node.id == name
    return any(
        _exposes(child, name, accounts)
        for child in ast.iter_child_nodes(node)
        if isinstance(child, ast.expr)
    )


@final
class _Scanner(ast.NodeVisitor):
    """Collect the logging calls of one module that can print a refusal."""

    __slots__ = (
        "_accounts",
        "_aliases",
        "_caught",
        "_held",
        "_path",
        "_scope",
        "_sites",
    )

    _path: str
    _scope: list[str]
    _aliases: dict[str, str]
    _accounts: set[str]
    _caught: list[str]
    _held: set[str]
    _sites: list[_Site]

    def __new__(cls, path: str, tree: ast.Module) -> _Scanner:
        self = super().__new__(cls)
        self._path = path
        self._scope = []
        self._aliases = _log_aliases(tree)
        self._accounts = set()
        self._caught = []
        self._held = set()
        self._sites = []
        self.visit(tree)
        return self

    @property
    def sites(self) -> list[_Site]:
        return self._sites

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._scope.append(node.name)
        self.generic_visit(node)
        self._scope.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._enter_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._enter_function(node)

    def _enter_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        # What a function catches and binds is its own: a nested function runs
        # later, in its own scope.
        outer = self._accounts, self._caught, self._held
        self._accounts = _names_bound_from_account(node)
        self._caught = []
        self._held = _parameters_holding_a_failure(node)
        self._scope.append(node.name)
        self.generic_visit(node)
        self._scope.pop()
        self._accounts, self._caught, self._held = outer

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        names = (
            _terminal_names(node.type) if node.type is not None else {"BaseException"}
        )
        holds = bool(node.name) and any(
            n in _HANDLED_TYPES or n.endswith("FAILURES") for n in names
        )
        if holds and node.name:
            self._caught.append(node.name)
        self.generic_visit(node)
        if holds and node.name:
            self._caught.pop()

    def visit_Assign(self, node: ast.Assign) -> None:
        self._bind(node)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self._bind(node)
        self.generic_visit(node)

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        self._bind(node)
        self.generic_visit(node)

    def visit_NamedExpr(self, node: ast.NamedExpr) -> None:
        self._bind(node)
        self.generic_visit(node)

    def _bind(self, node: ast.AST) -> None:
        """Hold the names bound from a ``.exception()`` call or a held exception."""
        value, names = _bindings(node)
        if value is None:
            return
        is_exception_call = (
            isinstance(value, ast.Call)
            and isinstance(value.func, ast.Attribute)
            and value.func.attr == "exception"
            and not value.args
        )
        if is_exception_call or any(
            _exposes(value, held, self._accounts) for held in self._names()
        ):
            self._held |= names

    def _names(self) -> list[str]:
        return [*self._caught, *sorted(self._held)]

    def visit_Call(self, node: ast.Call) -> None:
        for keyword in node.keywords:
            if keyword.arg == "exc_info":
                expr = ast.unparse(keyword.value)
                self._add(node, f"exc_info={expr}", safe=self._is_safe(expr, keyword))
        method = _log_method(node, self._aliases)
        if method is not None:
            self._scan_log_call(node, method)
        self.generic_visit(node)

    def _scan_log_call(self, node: ast.Call, method: str) -> None:
        if method == "exception":
            self._add(node, "exception()", safe=False)
        for keyword in node.keywords:
            if keyword.arg is None:
                self._add(node, f"**{ast.unparse(keyword.value)}", safe=False)
        for arg in _message_arguments(node, method):
            if _prints_current_failure(arg) or any(
                _exposes(arg, name, self._accounts) for name in self._names()
            ):
                self._add(node, f"message: {ast.unparse(arg)}", safe=False)

    def _is_safe(self, expr: str, keyword: ast.keyword) -> bool:
        """Whether the traceback asked for is none, withheld or an account's."""
        value = keyword.value
        return (
            expr in _SAFE
            or expr.startswith("UnloggableError.traceable(")
            or (
                isinstance(value, ast.Attribute)
                and value.attr == "trace"
                and isinstance(value.value, ast.Name)
                and value.value.id in self._accounts
            )
        )

    def _add(self, node: ast.Call, expr: str, *, safe: bool) -> None:
        qualname = ".".join(self._scope) or "<module>"
        self._sites.append(_Site(self._path, qualname, node.lineno, expr, safe=safe))


def _sites_in(relative: str, source: str) -> list[_Site]:
    return _Scanner(relative, ast.parse(source)).sites


def _all_sites() -> list[_Site]:
    return [
        site
        for path in sorted(SRC.rglob("*.py"))
        for site in _sites_in(
            path.relative_to(SRC).as_posix(), path.read_text(encoding="utf-8")
        )
    ]


def test_no_log_call_can_print_a_biffd_refusal() -> None:
    """Fail on a log call that can print a refusal's words, or its traceback.

    Walks every module under ``src/biff``; the module docstring says what that
    catches and what a static scan cannot.
    """
    unsafe = [
        site for site in _all_sites() if site.is_unsafe and site.key not in _ALLOWED
    ]

    assert [str(site) for site in unsafe] == []


def test_every_allowance_still_names_a_log_call() -> None:
    """An allowance whose log call is gone is removed, so the list stays honest."""
    live = {site.key for site in _all_sites() if site.is_unsafe}

    assert sorted(set(_ALLOWED) - live) == []


_BOUND = """
def f():
    account = BiffdRefusedError.account(exc)
    logger.error("m %s", account.why, exc_info=account.trace)
"""


@pytest.mark.parametrize(
    ("source", "found"),
    [
        ("logger.warning('x', exc_info=True)", ["exc_info=True"]),
        ("logger.exception('x')", ["exception()"]),
        ("logging.exception('x')", ["exception()"]),
        ("logging.getLogger(__name__).exception('x')", ["exception()"]),
        ("LOGGER.exception(msg='x')", ["exception()"]),
        ("biff_log.exception()", ["exception()"]),
        ("self._log.exception('x')", ["exception()"]),
        ("self._log.log(1, 'x', exc_info=exc)", ["exc_info=exc"]),
        ("logger.warning('x', **extra)", ["**extra"]),
        ("log.info('x', **{'exc_info': True})", ["**{'exc_info': True}"]),
        ("helper.exception(msg='x')", ["exception()"]),
        ("helper.exception('x')", ["exception()"]),
        ("task.exception()", []),
        ("future.exception()", []),
        ("logger.warning('x')", []),
        ("logger.warning('x', exc_info=False)", []),
        ("logger.warning('x', exc_info=UnloggableError.traceable(exc))", []),
        (_BOUND, []),
        (
            "def f():\n    logger.error('m', exc_info=account.trace)",
            ["exc_info=account.trace"],
        ),
        (
            "def f():\n    a = other(exc)\n    logger.error('m', exc_info=a.trace)",
            ["exc_info=a.trace"],
        ),
    ],
)
def test_the_scan_sees_the_tracebacks_it_claims_to(
    source: str, found: list[str]
) -> None:
    sites = [site.expr for site in _sites_in("m.py", source) if site.is_unsafe]

    assert sites == found


def _handler(exception: str, call: str) -> str:
    return (
        "def f():\n    try:\n        g()\n"
        f"    except {exception} as exc:\n        {call}\n"
    )


@pytest.mark.parametrize(
    ("exception", "call", "found"),
    [
        ("DaemonError", "logger.warning('x %s', exc)", ["message: exc"]),
        ("ToolError", "logger.warning('x %s', str(exc))", ["message: str(exc)"]),
        ("Exception", "logger.warning('x %s', repr(exc))", ["message: repr(exc)"]),
        ("BaseException", "logger.warning(f'x {exc}')", ["message: f'x {exc}'"]),
        ("(OSError, DaemonError)", "logger.info('x %s', exc)", ["message: exc"]),
        ("DaemonCommand.FAILURES", "log.error('x %s', exc)", ["message: exc"]),
        ("FAILURES", "self._log.error(msg=f'x {exc!s}')", ["message: f'x {exc!s}'"]),
        ("Exception", "logger.log(40, 'x %s', exc)", ["message: exc"]),
        ("Exception", "logger.warning('x %s', UnloggableError.loggable(exc))", []),
        ("Exception", "logger.warning('x %s', type(exc).__name__)", []),
        ("Exception", "logger.warning('x %s', RefusalError.place_of(exc))", []),
        ("Exception", "logger.warning('x %s', BiffdRefusedError.account(exc).why)", []),
        ("OSError", "logger.warning('x %s', exc)", []),
        ("Exception", "logger.warning('x')", []),
    ],
)
def test_the_scan_sees_the_messages_it_claims_to(
    exception: str, call: str, found: list[str]
) -> None:
    sites = [site.expr for site in _sites_in("m.py", _handler(exception, call))]

    assert sites == found


def test_a_nested_function_does_not_inherit_what_its_parent_caught() -> None:
    source = (
        "def f():\n"
        "    try:\n"
        "        g()\n"
        "    except Exception as exc:\n"
        "        def later():\n"
        "            logger.warning('x %s', exc)\n"
    )

    assert _sites_in("m.py", source) == []


def test_an_allowance_is_keyed_by_function_not_by_file() -> None:
    source = (
        "def a():\n    logger.exception('x')\ndef b():\n    logger.exception('x')\n"
    )

    assert [site.key for site in _sites_in("m.py", source)] == [
        ("m.py", "a", "exception()"),
        ("m.py", "b", "exception()"),
    ]


def _exprs(source: str) -> list[str]:
    return [site.expr for site in _sites_in("m.py", source) if site.is_unsafe]


@pytest.mark.parametrize(
    ("source", "found"),
    [
        # An exception that arrives as a parameter.
        (
            "def f(cause: DaemonError):\n    logger.warning('x %s', cause)",
            ["message: cause"],
        ),
        (
            "def f(e: OSError | None):\n    logger.warning('x %s', e)",
            ["message: e"],
        ),
        ("def f(exc):\n    logger.warning('x %s', exc)", ["message: exc"]),
        ("def f(error):\n    logger.warning(f'x {error}')", ["message: f'x {error}'"]),
        ("def f(count: int):\n    logger.warning('x %s', count)", []),
        ("def f(other):\n    logger.warning('x %s', other)", []),
        (
            (
                "def f(cause: Exception):\n"
                "    logger.warning('x %s', UnloggableError.loggable(cause))"
            ),
            [],
        ),
        # A walrus, or a plain binding, from ``.exception()``.
        (
            (
                "def f(task):\n"
                "    if (exc := task.exception()) is not None:\n"
                "        logger.warning('x %s', exc)"
            ),
            ["message: exc"],
        ),
        (
            "def f(task):\n    err = task.exception()\n    logger.warning('x %s', err)",
            ["message: err"],
        ),
        # A value stored first.
        (
            "def f(exc: Exception):\n    text = str(exc)\n    logger.warning(text)",
            ["message: text"],
        ),
        (
            "def f(exc: Exception):\n    e2 = exc\n    logger.warning('x %s', e2)",
            ["message: e2"],
        ),
        (
            (
                "def f(exc: Exception):\n"
                "    msg = f'failed: {exc}'\n"
                "    logger.warning('%s', msg)"
            ),
            ["message: msg"],
        ),
        (
            (
                "def f(exc: Exception):\n"
                "    first = exc\n"
                "    second = first\n"
                "    logger.warning('%s', second)"
            ),
            ["message: second"],
        ),
        (
            (
                "def f(exc: Exception):\n"
                "    words = UnloggableError.loggable(exc)\n"
                "    logger.warning('%s', words)"
            ),
            [],
        ),
        (
            (
                "def f(exc: Exception):\n"
                "    kind = type(exc).__name__\n"
                "    logger.warning('%s', kind)"
            ),
            [],
        ),
        (
            (
                "def f(exc: Exception):\n"
                "    is_known = isinstance(exc, OSError)\n"
                "    logger.warning('%s', is_known)"
            ),
            [],
        ),
        # An alias of a log method.
        (
            "w = logger.warning\ndef f(exc: Exception):\n    w('x %s', exc)",
            ["message: exc"],
        ),
        (
            "def f(exc: Exception):\n    w = logger.warning\n    w('x %s', exc)",
            ["message: exc"],
        ),
        (
            (
                "def f(exc: Exception):\n"
                "    w = getattr(logger, 'warning')\n"
                "    w('x %s', exc)"
            ),
            ["message: exc"],
        ),
        (
            "def f(exc: Exception):\n    getattr(logger, 'warning')('x %s', exc)",
            ["message: exc"],
        ),
        (
            "def f(exc: Exception, level):\n    getattr(logger, level)('x %s', exc)",
            ["message: exc"],
        ),
        (
            "def f():\n    w = logger.exception\n    w('x')",
            ["exception()"],
        ),
        (
            (
                "class C:\n"
                "    def f(self, exc: Exception):\n"
                "        self._warn = self._log.warning\n"
                "        self._warn('x %s', exc)"
            ),
            ["message: exc"],
        ),
        # The failure in flight, printed without a name.
        (
            "def f():\n    logger.warning('x %s', traceback.format_exc())",
            ["message: traceback.format_exc()"],
        ),
        (
            "def f():\n    logger.warning('x %s', sys.exc_info())",
            ["message: sys.exc_info()"],
        ),
        (
            "def f():\n    logger.warning('x', exc_info=sys.exc_info())",
            ["exc_info=sys.exc_info()"],
        ),
        # extra= carries an exception.
        (
            "def f(exc: Exception):\n    logger.warning('x', extra={'why': exc})",
            ["message: {'why': exc}"],
        ),
        # Any receiver given a message that is not a literal.
        (
            "def f(exc: Exception):\n    reporter.warning(str(exc))",
            ["message: str(exc)"],
        ),
        (
            "def f(exc: Exception):\n    self._reporter.error(text, exc)",
            ["message: exc"],
        ),
        (
            "def f(exc: Exception):\n    self._reporter.info(exc.args[0])",
            ["message: exc.args[0]"],
        ),
        ("def f(fut):\n    fut.exception(5)", []),
    ],
)
def test_the_scan_catches_the_forms_a_reviewer_probed(
    source: str, found: list[str]
) -> None:
    assert _exprs(source) == found


@pytest.mark.parametrize(
    "exception",
    [
        "UnloggableError",
        "BiffdRefusedError",
        "HandshakeRefusedError",
        "UnreadableReplyError",
        "(OSError, BiffdRefusedError)",
    ],
)
def test_a_handler_naming_a_refusal_type_holds_it(exception: str) -> None:
    source = _handler(exception, "logger.warning('x %s', exc)")

    assert _exprs(source) == ["message: exc"]


@pytest.mark.parametrize(
    ("source", "found"),
    [
        (
            "def f(exc: Exception):\n    logger.warning('%s', exc.why)",
            ["message: exc.why"],
        ),
        (
            "def f(exc: Exception):\n    a = other()\n    logger.warning('%s', a.why)",
            [],
        ),
        (
            (
                "def f(exc: Exception):\n"
                "    account = BiffdRefusedError.account(exc)\n"
                "    logger.warning('%s', account.why)"
            ),
            [],
        ),
        (
            (
                "def f(exc: Exception):\n"
                "    logger.warning('%s', BiffdRefusedError.account(exc).why)"
            ),
            [],
        ),
        (
            (
                "def f(exc: Exception):\n"
                "    account = BiffdRefusedError.account(exc)\n"
                "    logger.warning('%s', account.refused)"
            ),
            [],
        ),
        (
            (
                "def f(exc: Exception):\n"
                "    unaccounted = make(exc)\n"
                "    logger.warning('%s', unaccounted.why)"
            ),
            ["message: unaccounted.why"],
        ),
    ],
)
def test_why_is_safe_only_as_an_accounts_attribute(
    source: str, found: list[str]
) -> None:
    assert _exprs(source) == found


def test_a_parameter_of_a_nested_function_is_its_own() -> None:
    source = (
        "def outer(exc: Exception):\n"
        "    def inner(count: int):\n"
        "        logger.warning('x %s', exc)\n"
    )

    assert _exprs(source) == []
