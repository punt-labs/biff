"""Guard: a `biff mcp` launch with a relay flag pins the in-process transport.

``biff mcp`` defaults to the daemon transport, which refuses ``--data-dir`` and
``--relay-url``.  A test or script that starts the process with either flag only
works when it selects the in-process transport, and a pin made in pytest does
not reach a child started through a client library that builds its own
environment.  The file that launches must set ``BIFF_MCP_TRANSPORT`` to
``inprocess`` in code: a comment or a ``daemon`` value does not count.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterable
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
_THIS = Path(__file__).resolve()
_VAR = "BIFF_MCP_TRANSPORT"
_RELAY_FLAGS = frozenset({"--data-dir", "--relay-url"})
_RUNNERS = frozenset({"biff", "uv", "uvx"})
# The one launcher that passes a relay flag to prove the daemon transport
# refuses it, so it chooses the transport per case rather than pinning it.
_REFUSAL_TESTS = frozenset({"tests/test_subprocess/test_default_transport.py"})
_SHELL_LAUNCH = re.compile(r"\bbiff mcp\b.*--(?:data-dir|relay-url)")
_SHELL_PIN = re.compile(rf"\b{_VAR}\s*[:=]\s*[\"']?inprocess\b")


def _strings(elts: Iterable[ast.expr]) -> set[str]:
    return {
        e.value
        for e in elts
        if isinstance(e, ast.Constant) and isinstance(e.value, str)
    }


def _is_const(node: ast.AST | None, value: str) -> bool:
    return isinstance(node, ast.Constant) and node.value == value


def _is_launch_argv(command: ast.expr | None, args: ast.expr) -> bool:
    """Whether *command* with *args* starts ``biff mcp`` with a relay flag."""
    if not isinstance(args, ast.List | ast.Tuple):
        return False
    words = _strings(args.elts)
    if "mcp" not in words or not words & _RELAY_FLAGS:
        return False
    named = (
        Path(command.value).name
        if isinstance(command, ast.Constant) and isinstance(command.value, str)
        else ""
    )
    return named in _RUNNERS or bool(words & _RUNNERS)


def _python_launches(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.List | ast.Tuple):
            # A single argv: the in-process CLI runner's list starts at "mcp".
            if _is_launch_argv(None, node) and "biff" in _strings(node.elts):
                return True
        elif isinstance(node, ast.Call):
            kws = {k.arg: k.value for k in node.keywords}
            if "args" in kws and _is_launch_argv(kws.get("command"), kws["args"]):
                return True
        elif isinstance(node, ast.Dict):
            pairs = {
                k.value: v
                for k, v in zip(node.keys, node.values, strict=True)
                if isinstance(k, ast.Constant) and isinstance(k.value, str)
            }
            if "args" in pairs and _is_launch_argv(pairs.get("command"), pairs["args"]):
                return True
    return False


def _is_pin_in_argv(node: ast.AST) -> bool:
    """A ``VAR=inprocess`` element of the list that is the ``biff mcp`` argv."""
    return (
        isinstance(node, ast.List | ast.Tuple)
        and "mcp" in _strings(node.elts)
        and f"{_VAR}=inprocess" in _strings(node.elts)
    )


def _is_pin_in_mapping(node: ast.AST) -> bool:
    """``{VAR: "inprocess"}`` or ``dict(VAR="inprocess")``, an environment."""
    if isinstance(node, ast.Dict):
        return any(
            _is_const(k, _VAR) and _is_const(v, "inprocess")
            for k, v in zip(node.keys, node.values, strict=True)
        )
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "dict"
        and any(
            k.arg == _VAR and _is_const(k.value, "inprocess") for k in node.keywords
        )
    )


def _is_pin_by_assignment(node: ast.AST) -> bool:
    """``env[VAR] = "inprocess"``."""
    return (
        isinstance(node, ast.Assign)
        and _is_const(node.value, "inprocess")
        and any(
            isinstance(t, ast.Subscript) and _is_const(t.slice, _VAR)
            for t in node.targets
        )
    )


def _is_pin_by_setenv(node: ast.AST) -> bool:
    """``monkeypatch.setenv(VAR, "inprocess")`` and its siblings."""
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in {"setenv", "setdefault", "putenv"}
        and len(node.args) >= 2
        and _is_const(node.args[0], _VAR)
        and _is_const(node.args[1], "inprocess")
    )


def _python_pins_in_process(tree: ast.AST) -> bool:
    """Whether code sets ``BIFF_MCP_TRANSPORT=inprocess`` where a child sees it.

    The string alone does not count: in a log or assertion message, a docstring
    or an unrelated list it reaches no child process.
    """
    checks = (
        _is_pin_in_argv,
        _is_pin_in_mapping,
        _is_pin_by_assignment,
        _is_pin_by_setenv,
    )
    return any(check(node) for node in ast.walk(tree) for check in checks)


def _shell_lines(text: str) -> list[str]:
    """Join backslash continuations and drop comment lines."""
    joined = re.sub(r"\\\r?\n\s*", " ", text)
    return [ln for ln in joined.splitlines() if not ln.lstrip().startswith("#")]


def launches_with_relay_flag(path: Path) -> bool:
    """Whether *path* starts ``biff mcp`` with ``--data-dir`` or ``--relay-url``."""
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".py":
        return _python_launches(ast.parse(text))
    return any(_SHELL_LAUNCH.search(ln) for ln in _shell_lines(text))


def pins_in_process_transport(path: Path) -> bool:
    """Whether *path* sets ``BIFF_MCP_TRANSPORT=inprocess`` in code."""
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".py":
        return _python_pins_in_process(ast.parse(text))
    return any(_SHELL_PIN.search(ln) for ln in _shell_lines(text))


def _launchers() -> list[Path]:
    roots = (_ROOT / "tests", _ROOT / "scripts", _ROOT / ".github" / "workflows")
    suffixes = {".py", ".sh", ".yml"}
    return sorted(
        p
        for root in roots
        for p in root.rglob("*")
        if p.is_file() and p.suffix in suffixes and p.resolve() != _THIS
        if launches_with_relay_flag(p)
    )


def _relative(path: Path) -> str:
    return path.relative_to(_ROOT).as_posix()


@pytest.mark.parametrize("path", _launchers(), ids=_relative)
def test_a_launch_with_a_relay_flag_pins_the_in_process_transport(path: Path) -> None:
    if _relative(path) in _REFUSAL_TESTS:
        assert "cannot be used with the daemon transport" in path.read_text(
            encoding="utf-8"
        ), f"{_relative(path)} is exempt only because it asserts the refusal"
        return

    assert pins_in_process_transport(path), (
        f"{_relative(path)} starts `biff mcp` with --data-dir or --relay-url but "
        f"never sets {_VAR}=inprocess in code (a comment or `daemon` does not "
        "count): the daemon transport is the default and refuses both flags.  Set "
        f"{_VAR}=inprocess in the launched process's environment, or start a "
        "real biffd and drop the flag"
    )


def test_the_guard_finds_the_launches_it_guards() -> None:
    names = {p.name for p in _launchers()}

    assert {"test_poc.py", "_client.py", "test_default_transport.py"} <= names


_LAUNCHES = {
    "argv_list.py": 'ARGV = ["uv", "run", "biff", "mcp", "--data-dir", "d"]\n',
    # Only `command` names the program in these two, so the keyword and dict
    # handling in the detector is what finds them.
    "command_and_args_call.py": (
        "from fastmcp.client.transports import StdioTransport\n"
        't = StdioTransport(command="biff", args=["mcp", "--data-dir", "x"])\n'
    ),
    "command_and_args_dict.py": (
        'CONFIG = {"command": "biff", "args": ["mcp", "--relay-url", ""]}\n'
    ),
    "continued.sh": "biff mcp --user kai \\\n    --data-dir /tmp/d\n",
    "continued.yml": "run: |\n  biff mcp --user kai \\\n    --relay-url ''\n",
}
_NOT_LAUNCHES = {
    "cli_runner.py": (
        'runner.invoke(app, ["mcp", "--user", "kai", "--data-dir", "d"])\n'
    ),
    "no_flag.py": 'ARGV = ["uv", "run", "biff", "mcp", "--user", "kai"]\n',
    "other_tool.py": (
        'CONFIG = {"command": "node", "args": ["mcp", "--data-dir", "d"]}\n'
    ),
    "commented.sh": "# biff mcp --user kai --data-dir /tmp/d\n",
}


@pytest.mark.parametrize("name", sorted(_LAUNCHES))
def test_the_detector_finds_every_launch_form(tmp_path: Path, name: str) -> None:
    path = tmp_path / name
    path.write_text(_LAUNCHES[name], encoding="utf-8")

    assert launches_with_relay_flag(path)


@pytest.mark.parametrize("name", sorted(_NOT_LAUNCHES))
def test_the_detector_ignores_what_is_not_a_launch(tmp_path: Path, name: str) -> None:
    path = tmp_path / name
    path.write_text(_NOT_LAUNCHES[name], encoding="utf-8")

    assert not launches_with_relay_flag(path)


_PINS = {
    "env_prefix.py": (
        'ARGS = ["env", "BIFF_MCP_TRANSPORT=inprocess", "uv", "run", "biff", "mcp"]\n'
    ),
    "dict.py": 'env = {"BIFF_MCP_TRANSPORT": "inprocess"}\n',
    "subscript.py": 'env["BIFF_MCP_TRANSPORT"] = "inprocess"\n',
    "dict_call.py": 'run(env=dict(BIFF_MCP_TRANSPORT="inprocess"))\n',
    "setenv.py": 'monkeypatch.setenv("BIFF_MCP_TRANSPORT", "inprocess")\n',
    "shell.sh": "BIFF_MCP_TRANSPORT=inprocess biff mcp --data-dir d\n",
    "workflow.yml": "env:\n  BIFF_MCP_TRANSPORT: inprocess\n",
}
_NOT_PINS = {
    "comment.py": '# env["BIFF_MCP_TRANSPORT"] = "inprocess"\n',
    "comment_in_list.py": (
        'ARGS = [\n    # "BIFF_MCP_TRANSPORT=inprocess",\n    "uv",\n]\n'
    ),
    # The string reaches no child process in these.
    "log_message.py": 'logger.info("BIFF_MCP_TRANSPORT=inprocess")\n',
    "assert_message.py": 'assert ok, "BIFF_MCP_TRANSPORT=inprocess"\n',
    "print_message.py": 'print("BIFF_MCP_TRANSPORT=inprocess")\n',
    "fail_message.py": 'pytest.fail("BIFF_MCP_TRANSPORT=inprocess")\n',
    "docstring.py": '"""Set BIFF_MCP_TRANSPORT=inprocess."""\n',
    "unrelated_list.py": 'NOTES = ["BIFF_MCP_TRANSPORT=inprocess", "x"]\n',
    "keyword_on_a_call.py": 'logger.info("m", BIFF_MCP_TRANSPORT="inprocess")\n',
    "daemon_prefix.py": (
        'ARGS = ["env", "BIFF_MCP_TRANSPORT=daemon", "uv", "run", "biff", "mcp"]\n'
    ),
    "daemon_dict.py": 'env = {"BIFF_MCP_TRANSPORT": "daemon"}\n',
    "daemon_setenv.py": 'monkeypatch.setenv("BIFF_MCP_TRANSPORT", "daemon")\n',
    "comment.sh": "# BIFF_MCP_TRANSPORT=inprocess\nbiff mcp --data-dir d\n",
    "daemon.sh": "BIFF_MCP_TRANSPORT=daemon biff mcp --data-dir d\n",
}


@pytest.mark.parametrize("name", sorted(_PINS))
def test_the_pin_check_accepts_every_form_of_the_pin(tmp_path: Path, name: str) -> None:
    path = tmp_path / name
    path.write_text(_PINS[name], encoding="utf-8")

    assert pins_in_process_transport(path)


@pytest.mark.parametrize("name", sorted(_NOT_PINS))
def test_the_pin_check_rejects_a_comment_and_a_daemon_value(
    tmp_path: Path, name: str
) -> None:
    path = tmp_path / name
    path.write_text(_NOT_PINS[name], encoding="utf-8")

    assert not pins_in_process_transport(path)
