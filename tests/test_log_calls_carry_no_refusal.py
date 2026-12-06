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
  or the ``.why`` of an account.  An unnamed failure counts the same: a zero-
  argument ``task.exception()`` or a ``gather(..., return_exceptions=True)`` used
  directly as the argument.

An exception is *held* in a function when it is bound by an ``except`` that names
a type that can carry a refusal; is a parameter annotated with an exception type,
or named ``cause``, ``exc``, ``error`` or ``failure`` with no annotation; is bound
from a ``.exception()`` call (``exc := task.exception()``); is a ``for`` or
comprehension target drawn from the results of ``gather(..., return_exceptions=
True)`` or from another held value (a key beside it in ``zip``, ``.items()`` or
``enumerate`` is not); is captured by a ``match`` pattern (``case X() as err``)
over a held value or a refusal type; or is a name assigned from an expression that
uses a held exception (``text = str(exc)``, ``e2 = exc``, ``msg = f"... {exc}"``).
Binding is settled per function (and module) to a fixed point: a name bound from
a held value anywhere in the function is held at every read of it, above the
assignment (the next turn of a loop) or in a closure defined before it.  A
function or lambda inside another holds what the outer one holds, except under a
name its own parameters take: it runs later but reads the same exception.

The types a handler can hold come from the class hierarchy, not a list: every
class under ``src/biff`` that reaches ``UnloggableError`` by its bases, and every
base of those through the builtins (``UnreadableReplyError`` is a
``ConnectionError``, so a handler for ``ConnectionError`` or ``OSError`` may hold
one).  A handler for a refusal type or a catch-all (``Exception``) always holds
one.  A handler for a base class, ``ExceptionGroup`` or ``BaseExceptionGroup``
(``except`` or ``except*``) holds one only when its ``try`` body can raise one:
it calls a function that raises or builds an unloggable failure, or calls one
that does, followed by name through the modules the file imports from.  A handler
whose body only reads a local file is not held.

A logging call is a call of a logging method on a receiver named like a logger,
an alias of one (``w = logger.warning``, ``getattr(logger, "warning")``), or any
receiver given a message.

What it cannot do: a static scan follows no value across functions.  A helper
that is handed a message built elsewhere, a failure stored on an object and
logged by another method, a ``functools.partial`` of a log method, an exception
reached through a container, a call through a function passed in as a value, and
a method reached only through an inherited class in a module the file does not
import are all invisible to it.  A ``gather`` whose awaitables arrive as a bare
name is taken to hold a failure, since the work cannot be seen.  Binding is
by name within a function, not by flow: a name assigned a failure on one path is
held on every path, which can flag a read that never sees it.
``tests/test_unloggable_log_sites.py`` drives real refusals through the real log
paths and is the second guard for those.
"""

from __future__ import annotations

import ast
import builtins
import functools
from collections.abc import Sequence
from pathlib import Path
from typing import final

import pytest

from biff.client.connection import DaemonError
from biff.unloggable import UnloggableError
from biff.unreadable_reply import UnreadableReplyError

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

# Handlers of these always hold a refusal, besides the refusal types themselves:
# the catch-alls that name nothing narrower.  ``ToolError`` is fastmcp's, which
# carries a refusal's words to the MCP client.
_CATCH_ALLS = frozenset({"Exception", "BaseException", "ToolError"})

# Refusal types that are not ``UnloggableError`` subclasses: the MCP tool's
# ``BiffdRefusedError`` (a ``ToolError``) and biffd's handshake refusal.
_EXCEPTION_GROUPS = frozenset({"ExceptionGroup", "BaseExceptionGroup"})
_OTHER_REFUSALS = frozenset({"BiffdRefusedError", "HandshakeRefusedError"})


@functools.cache
def _exception_families() -> tuple[frozenset[str], frozenset[str]]:
    """Return the unloggable classes of biff, and the base classes they have.

    Both come from the class hierarchy: the classes under ``src/biff`` that reach
    ``UnloggableError`` by their bases, and every ancestor of each, through biff's
    own classes and the builtins (``UnreadableReplyError`` is a
    ``ConnectionError``, so ``ConnectionError`` and ``OSError`` are bases).  A
    handler for a base class holds a refusal when its ``try`` body can raise one.
    """
    bases: dict[str, set[str]] = {}
    for path in SRC.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ClassDef):
                names = {n for base in node.bases for n in _terminal_names(base)}
                bases.setdefault(node.name, set()).update(names)
    unloggable = {"UnloggableError"}
    while grown := {c for c, bs in bases.items() if bs & unloggable} - unloggable:
        unloggable |= grown
    ancestors: set[str] = set()
    pending = list(unloggable)
    while pending:
        name = pending.pop()
        builtin = getattr(builtins, name, None)
        if isinstance(builtin, type):
            ancestors |= {c.__name__ for c in builtin.__mro__ if c is not object}
        for base in bases.get(name, set()) - ancestors:
            ancestors.add(base)
            pending.append(base)
    return frozenset(unloggable), frozenset(ancestors - unloggable)


def _refusal_types() -> frozenset[str]:
    """Return the types a handler or annotation names that always hold a refusal."""
    return _exception_families()[0] | _CATCH_ALLS | _OTHER_REFUSALS


def _base_types() -> frozenset[str]:
    """Return the types that may hold a refusal: its bases and exception groups.

    An exception group is no base of a refusal, but it carries whatever the
    tasks of a ``TaskGroup`` raised.
    """
    return (_exception_families()[1] | _EXCEPTION_GROUPS) - _CATCH_ALLS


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


def _every_parameter(arguments: ast.arguments) -> list[ast.arg]:
    return [
        *arguments.posonlyargs,
        *arguments.args,
        *arguments.kwonlyargs,
        *([arguments.vararg] if arguments.vararg else []),
        *([arguments.kwarg] if arguments.kwarg else []),
    ]


def _parameters_holding_a_failure(arguments: ast.arguments) -> set[str]:
    """Return the parameters that arrive as an exception.

    One annotated with an exception type, or named like one with no annotation.
    """
    held: set[str] = set()
    for argument in _every_parameter(arguments):
        if argument.annotation is None:
            if argument.arg in _FAILURE_PARAMETERS:
                held.add(argument.arg)
            continue
        names = _terminal_names(argument.annotation)
        if names & (_refusal_types() | _base_types()) or any(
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


def _exposes(node: ast.expr | ast.comprehension, name: str, accounts: set[str]) -> bool:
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
        if isinstance(child, ast.expr | ast.comprehension)
    )


type _Node = tuple[str, str]


def _module_name(relative: str) -> str:
    """Return the dotted module name of a path under ``src/biff``."""
    parts = ["biff", *relative.removesuffix(".py").split("/")]
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def _imports_of(relative: str, tree: ast.Module) -> dict[str, str]:
    """Return the module each name a file imports from biff comes from.

    ``from biff.client.connection import DaemonClient`` maps ``DaemonClient`` to
    ``biff.client.connection``; ``from biff.client import connection`` maps
    ``connection`` to ``biff.client`` (the call ``connection.x()`` is looked up
    there and in ``biff.client.connection``, see ``_Reach._targets``).
    """
    package = _module_name(relative).split(".")
    if not relative.endswith("__init__.py"):
        package = package[:-1]
    sources: dict[str, str] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        base = package[: len(package) - (node.level - 1)] if node.level else []
        source = ".".join([*base, *(node.module.split(".") if node.module else [])])
        if source.split(".")[0] == "biff":
            sources.update({a.asname or a.name: source for a in node.names})
    return sources


@final
class _Reach:
    """Which functions under ``src/biff`` can raise an unloggable failure.

    A function can when it raises or builds one, or calls a function that can.
    A call is followed to the functions it can mean: a bare name to the module
    that imports it (or the file's own), ``a.b()`` to ``b`` in the module ``a``
    came from, and any other receiver (``client.request()``, ``self._x.y()``)
    to ``y`` in this file or any biff module this file imports from.  Nothing
    reaches a function by name alone, so two classes with a ``read`` in
    unrelated modules do not clash.  What a scan of names cannot know, a call
    through a value passed in, it does not follow.
    """

    __slots__ = ("_defs", "_imports", "_raisers")

    _defs: dict[_Node, list[ast.AST]]
    _imports: dict[str, dict[str, str]]
    _raisers: set[_Node]

    def __new__(cls) -> _Reach:
        self = super().__new__(cls)
        self._defs = {}
        self._imports = {}
        for path in sorted(SRC.rglob("*.py")):
            relative = path.relative_to(SRC).as_posix()
            tree = ast.parse(path.read_text(encoding="utf-8"))
            module = _module_name(relative)
            self._imports[module] = _imports_of(relative, tree)
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                    self._defs.setdefault((module, node.name), []).extend(node.body)
        self._raisers = set()
        unloggable = _exception_families()[0]
        while grown := {
            node
            for node, body in self._defs.items()
            if node not in self._raisers and self._reaches(node[0], body, unloggable)
        }:
            self._raisers |= grown
        return self

    def can_raise(
        self,
        relative: str,
        imports: dict[str, str],
        nodes: Sequence[ast.AST],
    ) -> bool:
        """Whether running *nodes*, in the file *relative*, can raise one."""
        return self._reaches(
            _module_name(relative), nodes, _exception_families()[0], imports
        )

    def _reaches(
        self,
        module: str,
        nodes: Sequence[ast.AST],
        unloggable: frozenset[str],
        imports: dict[str, str] | None = None,
    ) -> bool:
        imports = self._imports[module] if imports is None else imports
        for root in nodes:
            for node in ast.walk(root):
                if isinstance(node, ast.Raise) and node.exc is not None:
                    if _terminal_names(node.exc) & unloggable:
                        return True
                elif isinstance(node, ast.Call):
                    if _terminal_names(node.func) & unloggable:
                        return True
                    targets = self._targets(module, imports, node)
                    if any(target in self._raisers for target in targets):
                        return True
        return False

    def _targets(
        self, module: str, imports: dict[str, str], call: ast.Call
    ) -> list[_Node]:
        """Return the functions *call* can mean."""
        func = call.func
        if isinstance(func, ast.Name):
            return [(imports.get(func.id, module), func.id)]
        if not isinstance(func, ast.Attribute):
            return []
        root: ast.expr = func
        while isinstance(root, ast.Attribute):
            root = root.value
        if isinstance(root, ast.Name) and root.id in imports:
            source = imports[root.id]
            return [(source, func.attr), (f"{source}.{root.id}", func.attr)]
        return [(m, func.attr) for m in {module, *imports.values()}]


@functools.cache
def _reach() -> _Reach:
    return _Reach()


def _is_gather_returning_failures(node: ast.expr) -> ast.Call | None:
    """Return *node* when it is ``[await] gather(..., return_exceptions=<not False>)``.

    The results of such a gather are the failures of what it gathered, returned
    rather than raised.
    """
    call = node.value if isinstance(node, ast.Await) else node
    if not (isinstance(call, ast.Call) and ast.unparse(call.func).endswith("gather")):
        return None
    returns_them = any(
        k.arg == "return_exceptions"
        and not (isinstance(k.value, ast.Constant) and k.value.value is False)
        for k in call.keywords
    )
    return call if returns_them else None


def _is_exception_call(value: ast.expr) -> bool:
    """Whether *value* is ``task.exception()``: the failure of a finished task."""
    return (
        isinstance(value, ast.Call)
        and isinstance(value.func, ast.Attribute)
        and value.func.attr == "exception"
        and not value.args
    )


def _unpacked_sources(iterable: ast.expr, count: int) -> list[ast.expr] | None:
    """Return what each name of a *count*-tuple loop target is drawn from.

    ``zip(a, b)`` gives ``a`` and ``b``; ``x.items()`` and ``enumerate(x)`` give a
    key or index, which is never a failure, and ``x``.  ``None`` for any other
    iterable: the names are then taken to be drawn from all of it.
    """
    if not isinstance(iterable, ast.Call):
        return None
    func = iterable.func
    name = func.attr if isinstance(func, ast.Attribute) else ast.unparse(func)
    key = ast.Constant(value=None)
    if name == "zip" and len(iterable.args) == count:
        return list(iterable.args)
    if count == 2 and isinstance(func, ast.Attribute) and name == "items":
        return [key, func.value]
    if count == 2 and name == "enumerate" and iterable.args:
        return [key, iterable.args[0]]
    return None


def _is_a_bare_name(node: ast.expr) -> bool:
    """Whether *node* is ``name`` or ``*name``: a value this scan cannot look into."""
    return isinstance(node, ast.Starred | ast.Name) and (
        isinstance(node, ast.Name) or isinstance(node.value, ast.Name)
    )


def _pattern_names(pattern: ast.pattern) -> set[str]:
    """Return the names a ``match`` pattern binds: ``as err``, ``*rest``, ``**rest``."""
    names: set[str] = set()
    for node in ast.walk(pattern):
        if isinstance(node, ast.MatchAs | ast.MatchStar) and node.name:
            names.add(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            names.add(node.rest)
    return names


def _names_a_refusal(pattern: ast.pattern) -> bool:
    """Whether a ``match`` pattern is a class pattern for a refusal type."""
    return any(
        isinstance(node, ast.MatchClass)
        and bool(_terminal_names(node.cls) & (_refusal_types() | _base_types()))
        for node in ast.walk(pattern)
    )


@final
class _Scanner(ast.NodeVisitor):
    """Collect the logging calls of one module that can print a refusal."""

    __slots__ = (
        "_accounts",
        "_aliases",
        "_body",
        "_caught",
        "_held",
        "_imports",
        "_outer",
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
    _body: list[ast.stmt]
    _imports: dict[str, str]
    _outer: list[tuple[set[str], list[str], set[str], list[ast.stmt]]]
    _sites: list[_Site]

    def __new__(cls, path: str, tree: ast.Module) -> _Scanner:
        self = super().__new__(cls)
        self._path = path
        self._scope = []
        self._aliases = _log_aliases(tree)
        self._accounts = set()
        self._caught = []
        self._held = set()
        self._body = []
        self._imports = _imports_of(path, tree)
        self._outer = []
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

    def visit_Module(self, node: ast.Module) -> None:
        self._visit_settled(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._enter_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._enter_function(node)

    def _enter_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self._enter_closure(node.args, _names_bound_from_account(node))
        self._scope.append(node.name)
        self._visit_settled(node)
        self._scope.pop()
        self._leave_closure()

    def visit_Lambda(self, node: ast.Lambda) -> None:
        self._enter_closure(node.args, set())
        self._visit_settled(node)
        self._leave_closure()

    def _visit_settled(self, node: ast.AST) -> None:
        """Visit *node* until the held names stop growing; keep the last visit.

        A name is held wherever it is read once it is bound from a held value
        anywhere in the function: before the assignment in the text (the next
        turn of a loop), or in a closure defined above it.  Each visit starts
        from what the one before found; the sites of all but the last are
        dropped, because they were found with fewer names held.
        """
        mark = len(self._sites)
        while True:
            before = set(self._held)
            del self._sites[mark:]
            self.generic_visit(node)
            if self._held == before:
                return

    def _enter_closure(self, arguments: ast.arguments, accounts: set[str]) -> None:
        """Enter a function or lambda: it sees what the code around it holds.

        A closure runs later but reads the enclosing function's names, so an
        exception the enclosing function holds is held in it too, unless one of
        its own parameters takes the name.
        """
        self._outer.append((self._accounts, self._caught, self._held, self._body))
        own = {argument.arg for argument in _every_parameter(arguments)}
        self._accounts = (self._accounts - own) | accounts
        self._caught = [n for n in self._caught if n not in own]
        self._held = (self._held - own) | _parameters_holding_a_failure(arguments)
        self._body = []

    def _leave_closure(self) -> None:
        self._accounts, self._caught, self._held, self._body = self._outer.pop()

    def visit_Try(self, node: ast.Try) -> None:
        self._visit_try(node)

    def visit_TryStar(self, node: ast.TryStar) -> None:
        self._visit_try(node)

    def _visit_try(self, node: ast.Try | ast.TryStar) -> None:
        """Visit a ``try``; its handlers know what its body can raise."""
        for statement in node.body:
            self.visit(statement)
        outer = self._body
        self._body = node.body
        for handler in node.handlers:
            self.visit(handler)
        self._body = outer
        for statement in [*node.orelse, *node.finalbody]:
            self.visit(statement)

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        names = (
            _terminal_names(node.type) if node.type is not None else {"BaseException"}
        )
        holds = bool(node.name) and (
            bool(names & _refusal_types())
            or any(n.endswith("FAILURES") for n in names)
            or (bool(names & _base_types()) and self._can_raise(self._body))
        )
        if holds and node.name:
            self._caught.append(node.name)
        self.generic_visit(node)
        if holds and node.name:
            self._caught.pop()

    def visit_For(self, node: ast.For) -> None:
        self._bind_loop(node.target, node.iter)
        self.generic_visit(node)

    def visit_AsyncFor(self, node: ast.AsyncFor) -> None:
        self._bind_loop(node.target, node.iter)
        self.generic_visit(node)

    def visit_ListComp(self, node: ast.ListComp) -> None:
        self._visit_comprehension(node, node.generators)

    def visit_SetComp(self, node: ast.SetComp) -> None:
        self._visit_comprehension(node, node.generators)

    def visit_DictComp(self, node: ast.DictComp) -> None:
        self._visit_comprehension(node, node.generators)

    def visit_GeneratorExp(self, node: ast.GeneratorExp) -> None:
        self._visit_comprehension(node, node.generators)

    def _visit_comprehension(
        self, node: ast.expr, generators: list[ast.comprehension]
    ) -> None:
        # ``generic_visit`` reaches the element before the loops that bind it.
        for generator in generators:
            self._bind_loop(generator.target, generator.iter)
        self.generic_visit(node)

    def _bind_loop(self, target: ast.expr, iterable: ast.expr) -> None:
        """Hold the loop names bound from an iterable that carries failures."""
        if isinstance(target, ast.Tuple):
            sources = _unpacked_sources(iterable, len(target.elts))
            if sources is not None:
                for element, source in zip(target.elts, sources, strict=True):
                    self._bind_loop(element, source)
                return
        if self._carries_failures(iterable):
            self._held |= _target_names(target)

    def visit_Match(self, node: ast.Match) -> None:
        self.visit(node.subject)
        for case in node.cases:
            if self._carries_failures(node.subject) or _names_a_refusal(case.pattern):
                self._held |= _pattern_names(case.pattern)
            self.visit(case)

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
        if value is not None and self._carries_failures(value):
            self._held |= names

    def _carries_failures(self, value: ast.expr) -> bool:
        """Whether *value* is an exception, or a container of them, or uses one."""
        return (
            _is_exception_call(value)
            or self._gathers_failures(value)
            or any(_exposes(value, held, self._accounts) for held in self._names())
        )

    def _gathers_failures(self, value: ast.expr) -> bool:
        """Whether *value* gathers failures of work that can raise a refusal.

        A name given to the gather is work built elsewhere, which cannot be
        looked into: it counts.
        """
        call = _is_gather_returning_failures(value)
        return call is not None and (
            any(_is_a_bare_name(arg) for arg in call.args) or self._can_raise(call.args)
        )

    def _can_raise(self, nodes: Sequence[ast.AST]) -> bool:
        """Whether running *nodes* in this module can raise an unloggable failure."""
        return _reach().can_raise(self._path, self._imports, nodes)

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
            if (
                _prints_current_failure(arg)
                or self._exposes_a_failure_in_hand(arg)
                or any(_exposes(arg, name, self._accounts) for name in self._names())
            ):
                self._add(node, f"message: {ast.unparse(arg)}", safe=False)

    def _exposes_a_failure_in_hand(self, node: ast.expr | ast.comprehension) -> bool:
        """Whether *node* uses ``task.exception()`` or gathered failures, unnamed.

        The same words-of-a-failure calls as ``_exposes`` make it safe.
        """
        if isinstance(node, ast.Call):
            spelled = ast.unparse(node.func)
            if spelled in _WORDS_OF_A_FAILURE or spelled == _ACCOUNT:
                return False
        if isinstance(node, ast.expr) and (
            _is_exception_call(node) or self._gathers_failures(node)
        ):
            return True
        return any(
            self._exposes_a_failure_in_hand(child)
            for child in ast.iter_child_nodes(node)
            if isinstance(child, ast.expr | ast.comprehension)
        )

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


# A call into biffd's client: what a ``try`` body does when it can raise a refusal.
_ASKS_BIFFD = "from biff.client.connection import DaemonClient\n"
_ASK = "await DaemonClient.connect()"


def _handler(exception: str, call: str, body: str = _ASK) -> str:
    return (
        f"{_ASKS_BIFFD}async def f():\n    try:\n        {body}\n"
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
        ("OSError", "logger.warning('x %s', exc)", ["message: exc"]),
        ("ConnectionError", "logger.warning('x %s', exc)", ["message: exc"]),
        ("(ValueError, OSError)", "logger.warning('x %s', exc)", ["message: exc"]),
        ("ValueError", "logger.warning('x %s', exc)", []),
        ("Exception", "logger.warning('x')", []),
    ],
)
def test_the_scan_sees_the_messages_it_claims_to(
    exception: str, call: str, found: list[str]
) -> None:
    sites = [site.expr for site in _sites_in("m.py", _handler(exception, call))]

    assert sites == found


def test_a_nested_function_logs_what_its_parent_caught() -> None:
    """A closure runs later but reads the exception the handler bound."""
    source = (
        "def f():\n"
        "    try:\n"
        "        g()\n"
        "    except Exception as exc:\n"
        "        def later():\n"
        "            logger.warning('x %s', exc)\n"
    )

    assert _exprs(source) == ["message: exc"]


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


@pytest.mark.parametrize(
    ("source", "found"),
    [
        # The inner function reads ``exc`` from the one around it.
        (
            (
                "def outer(exc: Exception):\n"
                "    def inner(count: int):\n"
                "        logger.warning('x %s', exc)\n"
            ),
            ["message: exc"],
        ),
        # Its own parameter of that name is its own value.
        (
            (
                "def outer(exc: Exception):\n"
                "    def inner(exc: int):\n"
                "        logger.warning('x %s', exc)\n"
            ),
            [],
        ),
        # Its own parameter of that name, an exception again, is held again.
        (
            (
                "def outer(exc: Exception):\n"
                "    def inner(exc: ValueError):\n"
                "        logger.warning('x %s', exc)\n"
            ),
            ["message: exc"],
        ),
        # A lambda is a closure too.
        (
            (
                "def outer(exc: Exception):\n"
                "    return lambda: logger.warning('x %s', exc)\n"
            ),
            ["message: exc"],
        ),
        (
            "def outer():\n    return lambda exc: logger.warning('x %s', exc)\n",
            ["message: exc"],
        ),
        (
            (
                "def outer(exc: Exception):\n"
                "    return lambda exc: logger.warning('x %s', exc)\n"
            ),
            ["message: exc"],
        ),
        (
            (
                "def outer(exc: Exception):\n"
                "    return lambda count: logger.warning('x %s', count)\n"
            ),
            [],
        ),
        # Three deep.
        (
            (
                "def a(exc: Exception):\n"
                "    def b():\n"
                "        def c():\n"
                "            logger.warning('x %s', exc)\n"
            ),
            ["message: exc"],
        ),
    ],
)
def test_a_closure_logs_what_the_function_around_it_holds(
    source: str, found: list[str]
) -> None:
    assert _exprs(source) == found


_GATHER = "await asyncio.gather(*tasks, return_exceptions=True)"


@pytest.mark.parametrize(
    ("source", "found"),
    [
        # A loop target drawn from gathered failures.
        (
            (
                f"async def f(tasks):\n    for r in {_GATHER}:\n"
                "        logger.warning('%s', r)\n"
            ),
            ["message: r"],
        ),
        (
            (
                f"async def f(tasks):\n    async for r in {_GATHER}:\n"
                "        logger.warning('%s', r)\n"
            ),
            ["message: r"],
        ),
        # The same, through a name first.
        (
            (
                f"async def f(tasks):\n    results = {_GATHER}\n"
                "    for r in results:\n        logger.warning('%s', r)\n"
            ),
            ["message: r"],
        ),
        (
            (
                f"async def f(tasks):\n    results = {_GATHER}\n"
                "    logger.warning('%s', results)\n"
            ),
            ["message: results"],
        ),
        # A comprehension target, in the element or the condition.
        (
            f"async def f(tasks):\n    [logger.warning('%s', r) for r in {_GATHER}]\n",
            ["message: r"],
        ),
        (
            f"async def f(tasks):\n    return {{r: str(r) for r in {_GATHER}}}\n",
            [],
        ),
        (
            "def f(task):\n    [logger.warning('%s', e) for e in [task.exception()]]\n",
            [],
        ),
        # A gather that raises, or whose result is a plain list, holds nothing.
        (
            (
                "async def f(tasks):\n    for r in await asyncio.gather(*tasks):\n"
                "        logger.warning('%s', r)\n"
            ),
            [],
        ),
        (
            (
                "async def f(tasks):\n"
                "    for r in await asyncio.gather(*tasks, return_exceptions=False):\n"
                "        logger.warning('%s', r)\n"
            ),
            [],
        ),
        # Gathered calls that do not reach biffd hold only what a relay raises.
        (
            (
                "async def f(relay):\n"
                "    results = await asyncio.gather(relay.x(), return_exceptions=1)\n"
                "    for r in results:\n        logger.warning('%s', r)\n"
            ),
            [],
        ),
        # Gathered calls into biffd's client do.
        (
            (
                f"{_ASKS_BIFFD}async def f():\n"
                "    results = await asyncio.gather(\n"
                "        DaemonClient.connect(), return_exceptions=True)\n"
                "    for r in results:\n        logger.warning('%s', r)\n"
            ),
            ["message: r"],
        ),
        # A key or an index drawn beside a failure is not one.
        (
            (
                f"async def f(tasks, keys):\n    results = {_GATHER}\n"
                "    for key, r in zip(keys, results):\n"
                "        logger.warning('%s %s', key, r)\n"
            ),
            ["message: r"],
        ),
        (
            (
                f"async def f(tasks):\n    results = {_GATHER}\n"
                "    for i, r in enumerate(results):\n"
                "        logger.warning('%s %s', i, r)\n"
            ),
            ["message: r"],
        ),
        (
            (
                f"async def f(tasks):\n    results = {_GATHER}\n"
                "    failed = {k: r for k, r in zip(tasks, results)}\n"
                "    for key, r in failed.items():\n"
                "        logger.warning('%s %s', key, r)\n"
            ),
            ["message: r"],
        ),
        # An exception reached through a held exception group.
        (
            (
                "def f(group: Exception):\n"
                "    for e in group.exceptions:\n        logger.warning('%s', e)\n"
            ),
            ["message: e"],
        ),
        ("def f(items):\n    for e in items:\n        logger.warning('%s', e)\n", []),
    ],
)
def test_a_name_drawn_from_failures_is_held(source: str, found: list[str]) -> None:
    assert _exprs(source) == found


@pytest.mark.parametrize(
    ("source", "found"),
    [
        # (1a) Bound later in the text, read on the next turn of a loop.
        (
            (
                "def f(jobs):\n"
                "    last = None\n"
                "    for job in jobs:\n"
                "        if last:\n"
                "            logger.warning('previous failed: %s', last)\n"
                "        try:\n"
                "            job()\n"
                "        except DaemonError as exc:\n"
                "            last = exc\n"
            ),
            ["message: last"],
        ),
        # (1b) A closure defined before the binding it reads.
        (
            (
                "def f(g):\n"
                "    def report():\n"
                "        logger.warning('failed: %s', saved)\n"
                "    try:\n"
                "        g()\n"
                "    except DaemonError as exc:\n"
                "        saved = exc\n"
                "    report()\n"
            ),
            ["message: saved"],
        ),
        # A name chained through several later bindings.
        (
            (
                "def f(g):\n"
                "    logger.warning('%s', c)\n"
                "    c = b\n"
                "    b = a\n"
                "    try:\n"
                "        g()\n"
                "    except DaemonError as exc:\n"
                "        a = exc\n"
            ),
            ["message: c"],
        ),
        # A later binding from something that is not a failure stays clear.
        (
            (
                "def f(g):\n"
                "    logger.warning('%s', note)\n"
                "    try:\n"
                "        g()\n"
                "    except DaemonError as exc:\n"
                "        note = 'failed'\n"
            ),
            [],
        ),
        # (2) An exception group around biffd calls.
        (
            (
                f"{_ASKS_BIFFD}async def f():\n"
                "    try:\n"
                "        async with asyncio.TaskGroup() as tg:\n"
                "            tg.create_task(DaemonClient.connect())\n"
                "    except ExceptionGroup as failed:\n"
                "        logger.warning('x %s', failed)\n"
            ),
            ["message: failed"],
        ),
        (
            (
                f"{_ASKS_BIFFD}async def f():\n"
                "    try:\n"
                "        await DaemonClient.connect()\n"
                "    except BaseExceptionGroup as failed:\n"
                "        logger.warning('x %s', failed)\n"
            ),
            ["message: failed"],
        ),
        (
            (
                f"{_ASKS_BIFFD}async def f():\n"
                "    try:\n"
                "        await DaemonClient.connect()\n"
                "    except* OSError as failed:\n"
                "        logger.warning('x %s', failed)\n"
            ),
            ["message: failed"],
        ),
        (
            (
                "async def f(path):\n"
                "    try:\n"
                "        path.read_text()\n"
                "    except ExceptionGroup as failed:\n"
                "        logger.warning('x %s', failed)\n"
            ),
            [],
        ),
        (
            "def f(failed: ExceptionGroup):\n    logger.warning('x %s', failed)\n",
            ["message: failed"],
        ),
        # (3) A task's failure given straight to the log.
        (
            "def f(task):\n    logger.warning('work failed: %s', task.exception())\n",
            ["message: task.exception()"],
        ),
        (
            "def f(task):\n    logger.warning('failed: %s', str(task.exception()))\n",
            ["message: str(task.exception())"],
        ),
        (
            "def f(task):\n    logger.warning(f'failed: {task.exception()}')\n",
            ["message: f'failed: {task.exception()}'"],
        ),
        (
            (
                "def f(task):\n"
                "    words = UnloggableError.loggable(task.exception())\n"
                "    logger.warning('x', UnloggableError.loggable(task.exception()))\n"
                "    logger.warning('failed: %s', words)\n"
            ),
            [],
        ),
        (
            "def f(task):\n    logger.warning('failed: %s', type(task.exception()))\n",
            [],
        ),
        ("def f(fut):\n    logger.warning('late: %s', fut.exception(5))\n", []),
    ],
)
def test_the_scan_catches_what_a_single_pass_missed(
    source: str, found: list[str]
) -> None:
    assert _exprs(source) == found


def test_a_gather_given_straight_to_the_log_is_held() -> None:
    source = (
        "async def f(tasks):\n"
        "    logger.warning('%s', await asyncio.gather(*tasks, return_exceptions=1))\n"
    )

    assert len(_exprs(source)) == 1


@pytest.mark.parametrize(
    ("source", "found"),
    [
        (
            (
                "def f(exc: Exception):\n"
                "    match exc:\n"
                "        case ValueError() as err:\n"
                "            logger.warning('%s', err)\n"
            ),
            ["message: err"],
        ),
        (
            (
                "def f(x):\n"
                "    match x:\n"
                "        case DaemonError() as err:\n"
                "            logger.warning('%s', err)\n"
            ),
            ["message: err"],
        ),
        (
            (
                "def f(exc: Exception):\n"
                "    match exc:\n"
                "        case other:\n"
                "            logger.warning('%s', other)\n"
            ),
            ["message: other"],
        ),
        (
            (
                "def f(x):\n"
                "    match x:\n"
                "        case int() as n:\n"
                "            logger.warning('%s', n)\n"
            ),
            [],
        ),
    ],
)
def test_a_match_capture_is_held_when_it_binds_a_failure(
    source: str, found: list[str]
) -> None:
    assert _exprs(source) == found


@pytest.mark.parametrize(
    ("exception", "body", "found"),
    [
        # A body that asks biffd.
        ("OSError", _ASK, ["message: exc"]),
        ("ConnectionError", _ASK, ["message: exc"]),
        ("(OSError, ValueError)", _ASK, ["message: exc"]),
        ("Exception", _ASK, ["message: exc"]),
        ("ValueError", _ASK, []),
        # A body that reads a local file, or calls what it cannot see into.
        ("OSError", "path.read_text()", []),
        ("OSError", "g()", []),
        ("OSError", "self._store.forget(key)", []),
        # A catch-all is held whatever the body does.
        ("Exception", "g()", ["message: exc"]),
        ("BaseException", "g()", ["message: exc"]),
        ("DaemonError", "g()", ["message: exc"]),
        ("UnreadableReplyError", "g()", ["message: exc"]),
    ],
)
def test_a_handler_for_a_base_class_holds_what_its_body_can_raise(
    exception: str, body: str, found: list[str]
) -> None:
    source = (
        f"{_ASKS_BIFFD}"
        f"async def f():\n    try:\n        {body}\n"
        f"    except {exception} as exc:\n        logger.warning('x %s', exc)\n"
    )

    assert _exprs(source) == found


def test_a_function_that_can_raise_is_followed_across_modules() -> None:
    source = (
        "from biff.client.host import connect_running\n"
        "async def f():\n"
        "    try:\n        await connect_running()\n"
        "    except OSError as exc:\n        logger.warning('x %s', exc)\n"
    )

    assert _exprs(source) == ["message: exc"]


def test_the_handled_types_are_the_unloggable_classes_and_their_bases() -> None:
    """The scan's families match the classes Python builds, MRO included."""
    assert {DaemonError, UnreadableReplyError} <= set(UnloggableError.__subclasses__())
    live: list[type[BaseException]] = []
    pending: list[type[BaseException]] = [UnloggableError]
    while pending:
        cls = pending.pop()
        # Other tests subclass it in their own modules.
        if cls.__module__.startswith("biff."):
            live.append(cls)
        pending.extend(cls.__subclasses__())
    mro = {c.__name__ for cls in live for c in cls.__mro__ if c is not object}
    unloggable, bases = _exception_families()

    assert {c.__name__ for c in live} <= unloggable
    assert mro <= unloggable | bases
    assert {"OSError", "ConnectionError"} <= bases
