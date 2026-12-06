"""A log call cannot print a biffd refusal, by its traceback or its arguments."""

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
# arguments are.  Any other receiver is a logging call only when it is called
# with a message: a string or an ``msg=`` keyword.  That is what keeps
# ``task.exception()`` and ``future.exception()`` out of the scan.
_LOGGER_NAMES = frozenset(
    {"logger", "_logger", "log", "_log", "logging", "LOGGER", "biff_log", "getLogger"}
)

# Traceback arguments that cannot carry a refusal: no traceback.
_SAFE = frozenset({"False", "None"})

# Exception types whose handler can be holding a biffd refusal.
_HANDLED_TYPES = frozenset({"DaemonError", "ToolError", "Exception", "BaseException"})

# Calls that turn an exception into words a log may carry.
_WORDS_OF_A_FAILURE = frozenset(
    {
        "UnloggableError.loggable",
        "RefusalError.place_of",
        "DaemonCommand.words_of",
        "type",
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
    (
        "commands/_talk_accept.py",
        "Acceptance.publish",
        "message: TalkFrame.failure(exc)",
    ): ("TalkFrame.failure gives the kind and place, never the text"),
    (
        "commands/_talk_invite.py",
        "Invitation.send",
        "message: TalkFrame.failure(exc)",
    ): ("TalkFrame.failure gives the kind and place, never the text"),
    ("commands/talk_read.py", "TalkReadout.take", "exception()"): (
        "sends over a relay, not biffd"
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
    """Return the names an ``except`` clause or a receiver ends in."""
    if isinstance(node, ast.Name):
        return {node.id}
    if isinstance(node, ast.Attribute):
        return {node.attr}
    if isinstance(node, ast.Tuple):
        return {name for element in node.elts for name in _terminal_names(element)}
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


def _message_arguments(call: ast.Call) -> list[ast.expr]:
    """Return what a log call formats: its message, its arguments, ``msg=``."""
    func = call.func
    skipped = 1 if isinstance(func, ast.Attribute) and func.attr == "log" else 0
    keywords = [k.value for k in call.keywords if k.arg in ("msg", "args")]
    return [*call.args[skipped:], *keywords]


def _is_log_call(call: ast.Call) -> bool:
    """Whether *call* is a statement-level logging call, on any receiver.

    A method of ``logging`` on a receiver named like a logger, or on any receiver
    when called with a message: a string, an f-string, a ``%`` format or ``msg=``.
    ``task.exception()`` and ``future.exception()`` have neither, so they are not
    logging calls.
    """
    func = call.func
    if not isinstance(func, ast.Attribute) or func.attr not in _LOG_METHODS:
        return False
    if _terminal_names(func.value) & _LOGGER_NAMES:
        return True
    messages = _message_arguments(call)
    has_msg_keyword = any(k.arg == "msg" for k in call.keywords)
    return has_msg_keyword or bool(messages and _is_message(messages[0]))


def _names_bound_from_account(func: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    """Return the names *func* itself binds from ``BiffdRefusedError.account(...)``."""
    bound: set[str] = set()
    pending: list[ast.AST] = list(func.body)
    while pending:
        node = pending.pop()
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            continue
        pending.extend(ast.iter_child_nodes(node))
        value: ast.expr | None = None
        targets: list[ast.expr] = []
        if isinstance(node, ast.Assign):
            value, targets = node.value, node.targets
        elif (isinstance(node, ast.AnnAssign) and node.value is not None) or isinstance(
            node, ast.NamedExpr
        ):
            value, targets = node.value, [node.target]
        if isinstance(value, ast.Call) and ast.unparse(value.func) == _ACCOUNT:
            bound.update(t.id for t in targets if isinstance(t, ast.Name))
    return bound


def _exposes(node: ast.expr, name: str) -> bool:
    """Whether evaluating *node* hands the caught exception *name*'s words on.

    ``UnloggableError.loggable(exc)``, ``RefusalError.place_of(exc)``,
    ``type(exc)`` and an account's ``.why`` give words a log may carry.  Any other
    use of the name is a use of its text: bare, ``str()``, ``repr()``, ``!s``.
    """
    if isinstance(node, ast.Call) and ast.unparse(node.func) in _WORDS_OF_A_FAILURE:
        return False
    if isinstance(node, ast.Attribute) and node.attr == "why":
        return False
    if isinstance(node, ast.Name):
        return node.id == name
    return any(
        _exposes(child, name)
        for child in ast.iter_child_nodes(node)
        if isinstance(child, ast.expr)
    )


@final
class _Scanner(ast.NodeVisitor):
    """Collect the logging calls of one module that can print a refusal."""

    __slots__ = ("_accounts", "_caught", "_path", "_scope", "_sites")

    _path: str
    _scope: list[str]
    _accounts: set[str]
    _caught: list[str]
    _sites: list[_Site]

    def __new__(cls, path: str, tree: ast.Module) -> _Scanner:
        self = super().__new__(cls)
        self._path = path
        self._scope = []
        self._accounts = set()
        self._caught = []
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
        outer = self._accounts, self._caught
        self._accounts, self._caught = _names_bound_from_account(node), []
        self._scope.append(node.name)
        self.generic_visit(node)
        self._scope.pop()
        self._accounts, self._caught = outer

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

    def visit_Call(self, node: ast.Call) -> None:
        for keyword in node.keywords:
            if keyword.arg == "exc_info":
                expr = ast.unparse(keyword.value)
                self._add(node, f"exc_info={expr}", safe=self._is_safe(expr, keyword))
        if _is_log_call(node):
            self._scan_log_call(node)
        self.generic_visit(node)

    def _scan_log_call(self, node: ast.Call) -> None:
        if isinstance(node.func, ast.Attribute) and node.func.attr == "exception":
            self._add(node, "exception()", safe=False)
        for keyword in node.keywords:
            if keyword.arg is None:
                self._add(node, f"**{ast.unparse(keyword.value)}", safe=False)
        for name in self._caught:
            for arg in _message_arguments(node):
                if _exposes(arg, name):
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

    Walks every module under ``src/biff``.  A *logging call* is a call of a
    logging method (``debug`` ... ``critical``, ``exception``, ``log``) on any
    receiver that is named like a logger or that is called with a message (a
    string, f-string, ``%`` format or ``msg=``); ``task.exception()`` is neither.
    Two things fail, each unless it is in ``biff/daemon/`` (biffd's own log) or
    named in ``_ALLOWED`` by file, enclosing function and expression:

    * a traceback request: ``exception(...)`` on any receiver, ``exc_info=`` of
      anything but ``False``, ``None``, ``UnloggableError.traceable(...)`` or the
      ``.trace`` of a name that function binds from
      ``BiffdRefusedError.account(...)``, and a ``**`` argument, which can carry
      ``exc_info`` unseen;
    * inside an ``except`` that names ``DaemonError``, ``ToolError``,
      ``Exception``, ``BaseException`` or a ``FAILURES`` tuple, a message
      argument that uses the bound exception other than through
      ``UnloggableError.loggable(...)``, ``RefusalError.place_of(...)``,
      ``DaemonCommand.words_of(...)``, ``type(...)`` or an account's ``.why``.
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
