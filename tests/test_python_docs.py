"""Exercise Python documentation gates with passing and failing inputs."""

from __future__ import annotations

import io
import shutil
import subprocess
import sys
import tomllib
import zlib
from contextlib import chdir, redirect_stderr
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import Mock, patch

import pytest

from tools.check_python_docs import (
    doclint_findings,
    main,
    missing_api_symbols,
    tracker_references,
)

if TYPE_CHECKING:
    from collections.abc import Callable

_ROOT = Path(__file__).resolve().parents[1]
_TOOL = _ROOT / "tools" / "check_python_docs.py"


@dataclass(frozen=True)
class _Run:
    """What the documentation gate returned and wrote to standard error."""

    returncode: int
    stderr: str


def _run_doclint(path: Path) -> _Run:
    """Run the docstring gate on *path* in this process."""
    stderr = io.StringIO()
    # The gate reads ``pyproject.toml`` from the working directory.
    with (
        chdir(_ROOT),
        patch.object(sys, "argv", [str(_TOOL), "docstrings", str(path)]),
        redirect_stderr(stderr),
    ):
        returncode = main()
    return _Run(returncode, stderr.getvalue())


@pytest.mark.parametrize(
    ("source", "violation"),
    [
        (
            '''def f(timeout: int) -> int:
    """Return the timeout."""
    return timeout
''',
            "",
        ),
        (
            '''def f(path: str, timeout: int) -> str:
    """Read a file.

    Args:
        timeout: Limit the wait in seconds.
    """
    return path
''',
            "",
        ),
        (
            '''def f(timeout: int) -> int:
    """Read a file.

    Args:
        deadline: Limit the wait in seconds.
    """
    return timeout
''',
            "DOC103",
        ),
        (
            '''def f(timeout: int) -> int:
    """Read a file.

    Args:
        timeout: Limit the wait in seconds.
        deadline: Limit the wait before retrying.
    """
    return timeout
''',
            "DOC102",
        ),
        (
            '''def f(timeout: int) -> int:
    """Read a file.

    Args:
        timeout (int): Limit the wait in seconds.
    """
    return timeout
''',
            "DOC111",
        ),
        (
            '''def f(timeout: int) -> int:
    """Read a file.

    :param deadline: Limit the wait in seconds.
    """
    return timeout
''',
            "DOC003",
        ),
        (
            '''class Reader:
    """Read a file."""

    def __init__(self, timeout: int) -> None:
        """Set up the reader.

        Args:
            deadline: Limit the wait in seconds.
        """
''',
            "DOC103",
        ),
        (
            '''class Reader:
    """Read a file."""

    def __new__(cls, timeout: int) -> Reader:
        """Create a reader.

        Args:
            deadline: Limit the wait in seconds.
        """
        return super().__new__(cls)
''',
            "DOC103",
        ),
        (
            '''class Reader:
    """Read a file.

    Args:
        deadline: Limit the wait in seconds.
    """

    def __new__(cls, timeout: int) -> Reader:
        """Create a reader."""
        return super().__new__(cls)
''',
            "document constructor arguments on __new__",
        ),
        (
            '''class Reader:
    """Read a file."""

    def __new__(cls, timeout: int) -> Reader:
        """Create a reader.

        Args:
            timeout: Limit the wait in seconds.
        """
        return super().__new__(cls)
''',
            "",
        ),
        (
            '''def f(timeout: int) -> int:
    """Return the timeout.

    Args:
        malformed argument entry without a colon
    """
    return timeout
''',
            "DOC001",
        ),
        ("def f(:\n", "DOC002"),
    ],
)
def test_pydoclint_gate(tmp_path: Path, source: str, violation: str) -> None:
    path = tmp_path / "example.py"
    path.write_text(source, encoding="utf-8")
    result = _run_doclint(path)
    assert result.returncode == (1 if violation else 0), result.stderr
    assert violation in result.stderr if violation else not result.stderr


@pytest.mark.parametrize(
    ("returncode", "output"),
    [
        (0, "unexpected output"),
        (1, ""),
        (1, "tool crashed"),
        (1, "src/test.py:2: DOC999: Unrecognized diagnostic"),
        (1, "src/test.py:2: DOC103: Unrecognized argument mismatch format"),
        (2, "invocation error"),
    ],
)
def test_doclint_fails_closed(returncode: int, output: str) -> None:
    assert doclint_findings(returncode, output)


def test_missing_executable_fails_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    path = tmp_path / "example.py"
    path.write_text('"""A module."""\n', encoding="utf-8")
    result = _run_doclint(path)
    assert result.returncode == 1
    assert "uv" in result.stderr


def test_doclint_checks_paths_containing_tox(tmp_path: Path) -> None:
    directory = tmp_path / "checkout.tox"
    directory.mkdir()
    path = directory / "example.py"
    path.write_text(
        '''def f(timeout: int) -> int:
    """Return the timeout.

    Args:
        deadline: The obsolete parameter in seconds.
    """
    return timeout
''',
        encoding="utf-8",
    )
    result = _run_doclint(directory)
    assert result.returncode == 1
    assert "DOC103" in result.stderr


@pytest.mark.parametrize(
    "source",
    [
        '''def f(timeout: int, retries: int, limit: int) -> int:
    """Return the timeout.

    Args:
        timeout: The input in seconds.
        timeout: The input in minutes.
    """
    return timeout
''',
        '''class Client:
    """Create a client.

    Args:
        timeout: The input in seconds.
        timeout: The input in minutes.
    """

    def __init__(self, timeout: int, retries: int, limit: int):
        pass
''',
    ],
)
def test_repeated_parameter_is_not_selective_documentation(
    tmp_path: Path, source: str
) -> None:
    path = tmp_path / "example.py"
    path.write_text(source, encoding="utf-8")
    result = _run_doclint(path)
    assert result.returncode == 1
    assert "repeated Args entry 'timeout'" in result.stderr


def test_repeated_parameter_sections_fail(tmp_path: Path) -> None:
    path = tmp_path / "example.py"
    path.write_text(
        '''def f(timeout: int) -> int:
    """Return the timeout.

    Args:
        deadline: The obsolete parameter in seconds.

    Args:
        timeout: The input in seconds.
    """
    return timeout
''',
        encoding="utf-8",
    )
    result = _run_doclint(path)
    assert result.returncode == 1
    assert "repeated Args section" in result.stderr


@pytest.mark.parametrize(
    "opening",
    ["````text", '```` {.text title="Use `timeout`"}', "~~~text\n\n    ````text"],
)
def test_parameter_heading_inside_example_is_not_a_section(
    tmp_path: Path, opening: str
) -> None:
    path = tmp_path / "example.py"
    path.write_text(
        f'''def f(timeout: int) -> int:
    """Return the timeout.

    {opening}
    Args:
        deadline: Part of the example.
    ```
    ````

    Args:
        timeout: The input in seconds.
    """
    return timeout
''',
        encoding="utf-8",
    )
    result = _run_doclint(path)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("prefix", ["```timeout``` is measured in seconds.", "```text"])
def test_unpaired_fence_does_not_hide_duplicate_args(
    tmp_path: Path, prefix: str
) -> None:
    path = tmp_path / "example.py"
    path.write_text(
        f'''def f(timeout: int, retries: int, limit: int) -> int:
    """Return the timeout.

    {prefix}

    Args:
        timeout: The input in seconds.
        timeout: The input in minutes.
    """
    return timeout
''',
        encoding="utf-8",
    )
    result = _run_doclint(path)
    assert result.returncode == 1
    assert "repeated Args entry 'timeout'" in result.stderr


@pytest.mark.parametrize(
    ("decorator", "violation"),
    [
        ("@dataclass", ""),
        ("@dataclass(init=False)", "document constructor arguments on __new__"),
    ],
)
def test_class_args_account_for_generated_init(
    tmp_path: Path, decorator: str, violation: str
) -> None:
    path = tmp_path / "example.py"
    path.write_text(
        f'''from dataclasses import dataclass

{decorator}
class Reader:
    """Read a file.

    Args:
        timeout: Limit the wait in seconds.
    """

    timeout: int

    def __new__(cls, timeout: int) -> Reader:
        """Allocate a reader."""
        return super().__new__(cls)
''',
        encoding="utf-8",
    )
    result = _run_doclint(path)
    assert result.returncode == (1 if violation else 0), result.stderr
    assert violation in result.stderr


@pytest.mark.parametrize("gate", ["comments", "docstrings"])
def test_python_file_walk_does_not_skip_unreadable_directories(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    gate: str,
) -> None:
    error = PermissionError("unreadable directory")

    def walk(path: Path, *, on_error: Callable[[OSError], None]) -> None:
        assert path == tmp_path
        on_error(error)

    monkeypatch.setattr(Path, "walk", walk)
    monkeypatch.setattr(sys, "argv", [str(_TOOL), gate, str(tmp_path)])
    assert main() == 1
    assert "unreadable directory" in capsys.readouterr().err


def test_tracker_gate_ignores_executable_strings() -> None:
    source = '''"""PL-123."""
LINK = "https://github.com/punt-labs/biff/issues/9"

async def f() -> str:
    """Read the value (biff-ab12)."""
    # See https://linear.app/punt-labs/issue/pl-100/example.
    return "PR #42"

# PL-PL-2 is a lint rule, not a tracker reference.
# biff-check-mode and PL-123-example are not tracker tokens.
'''
    findings = tracker_references(source, "example.py")
    assert [line.split(":")[:2] for line in findings] == [
        ["example.py", "1"],
        ["example.py", "5"],
        ["example.py", "6"],
    ]


@pytest.mark.parametrize(("returncode", "output"), [(0, ""), (2, "broken tool")])
def test_doclint_uses_isolated_pinned_dependencies(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    returncode: int,
    output: str,
) -> None:
    path = tmp_path / "example.py"
    path.write_text('"""Example module."""\n', encoding="utf-8")
    runner = Mock(return_value=subprocess.CompletedProcess([], returncode, output))
    monkeypatch.setattr(subprocess, "run", runner)
    groups = tomllib.loads((_ROOT / "pyproject.toml").read_text())["dependency-groups"]
    assert not any(
        item.startswith(("pydoclint", "docstring-parser-fork"))
        for item in groups["dev"]
    )
    linter, parser = groups["doclint"]
    assert linter.startswith("pydoclint==") and parser.startswith(
        "docstring-parser-fork=="
    )
    monkeypatch.setattr(sys, "argv", [str(_TOOL), "docstrings", str(path)])

    assert main() == int(bool(returncode))
    assert list(runner.call_args.args[0])[:9] == [
        str(shutil.which("uv")),
        "tool",
        "run",
        "--quiet",
        "--from",
        linter,
        "--with",
        parser,
        "pydoclint",
    ]
    assert runner.call_args.args[0][-1] == str(path.resolve())
    assert runner.call_args.kwargs["env"]["RUST_LOG"] == "error"
    assert ("broken tool" in capsys.readouterr().err) == bool(returncode)


def test_the_docstring_gate_checks_every_path_it_is_given(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    (first / "one.py").write_text('"""One."""\n', encoding="utf-8")
    (second / "two.py").write_text('"""Two."""\n', encoding="utf-8")
    runner = Mock(return_value=subprocess.CompletedProcess([], 0, ""))
    monkeypatch.setattr(subprocess, "run", runner)
    monkeypatch.setattr(
        sys, "argv", [str(_TOOL), "docstrings", str(first), str(second)]
    )

    assert main() == 0
    checked = list(runner.call_args.args[0][-2:])
    assert checked == [
        str((first / "one.py").resolve()),
        str((second / "two.py").resolve()),
    ]


@pytest.mark.parametrize("gate", ["comments", "docstrings"])
def test_one_empty_source_fails_even_when_others_have_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    gate: str,
) -> None:
    full = tmp_path / "full"
    empty = tmp_path / "empty"
    full.mkdir()
    empty.mkdir()
    (full / "one.py").write_text('"""One."""\n', encoding="utf-8")
    monkeypatch.setattr(subprocess, "run", Mock())
    monkeypatch.setattr(sys, "argv", [str(_TOOL), gate, str(full), str(empty)])

    assert main() == 1
    assert str(empty) in capsys.readouterr().err


def test_the_docstring_scan_names_every_package_source_tree() -> None:
    line = next(
        line
        for line in (_ROOT / "Makefile").read_text(encoding="utf-8").splitlines()
        if line.startswith("PACKAGE_SRC :=")
    )
    named = set(line.removeprefix("PACKAGE_SRC :=").split())
    on_disk = {
        path.relative_to(_ROOT).as_posix()
        for path in (_ROOT / "packages").glob("*/src")
    }

    assert named == on_disk


def test_missing_api_directive_is_detected() -> None:
    header = (
        b"# Sphinx inventory version 2\n"
        b"# Project: biff\n"
        b"# Version: \n"
        b"# The remainder of this file is compressed using zlib.\n"
    )
    expected = missing_api_symbols(header + zlib.compress(b""))
    assert "biff.daemon.operations.who.who" in expected
    entries = "".join(f"{name} py:function 1 index.html#\x24 -\n" for name in expected)
    assert not missing_api_symbols(header + zlib.compress(entries.encode()))


@pytest.mark.parametrize(
    "name",
    [
        "biff-hook",
        "biff-dev",
        "biff-notify",
        "biff-specific",
        "biff-relay",
        "biff-sessions",
        "biff-inbox",
        "biff-names",
        "biff-import",
        "biff-addressable",
        "biff-enabled",
        "biff-default",
    ],
)
def test_tracker_gate_accepts_product_names(name: str) -> None:
    assert not tracker_references(f"# Run {name}.\n", "example.py")


@pytest.mark.parametrize("reference", ["biff-ka4", "biff-ecl", "biff-6vuv", "biff-ab"])
def test_tracker_gate_rejects_bead_ids(reference: str) -> None:
    assert tracker_references(f"# Fix {reference}.\n", "example.py")
