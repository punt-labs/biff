"""Check Python comments, docstring arguments, and generated API coverage."""

from __future__ import annotations

import argparse
import ast
import io
import os
import re
import shutil
import sys
import tokenize
import tomllib
import zlib
from pathlib import Path

from docstring_parser import DocstringStyle, ParseError, parse
from markdown import Markdown
from markdown.util import HTML_PLACEHOLDER_RE

from biff.wire.process_run import ProcessRun

_DOC_DIAGNOSTIC = re.compile(r".+:\d+: DOC(\d{3}): (.+)")
_REQUIRED_DOC_CODES = {1, 2, 3, 102, 111, 304}
_OPTIONAL_DOC_CODES = {
    101,
    104,
    105,
    106,
    107,
    108,
    109,
    110,
    *range(201, 204),
    *range(301, 304),
    *range(305, 308),
    *range(401, 406),
    *range(501, 505),
    *range(601, 608),
}
_OMITTED_ARGS = "Arguments in the function signature but not in the docstring:"
_STALE_ARGS = "Arguments in the docstring but not in the function signature:"
_ARGS_HEADER = re.compile(r"^(?:Args|Arguments|Parameters|Params):[ \t\r\f\v]*$", re.M)
_TRACKER_REFERENCE = re.compile(
    r"(?<![\w-])(?:PL-\d+|biff-(?!(?:dev|hook)\b)[a-z0-9]{2,4})(?![\w-])"
    r"|\b(?:PR|issue|pull request)\s+#\d+\b"
    r"|\blinear\.app/[^/\s]+/issue/[^/\s]+"
    r"|\bgithub\.com/[^/\s]+/[^/\s]+/(?:issues|pull)/\d+\b",
    re.IGNORECASE,
)
_API_SYMBOLS = frozenset(
    {
        "biff.daemon.operations.cli_context.CliContext",
        "biff.daemon.operations.commands",
        "biff.wire.command_result.CommandResult",
        "biff.daemon.operations.finger.finger",
        "biff.daemon.operations.last.last",
        "biff.daemon.operations.mesg.mesg",
        "biff.daemon.operations.plan.plan",
        "biff.daemon.operations.read.read",
        "biff.daemon.operations.status.status",
        "biff.daemon.operations.tty.tty",
        "biff.daemon.operations.wall.wall",
        "biff.daemon.operations.who.who",
        "biff.daemon.operations.write.write",
        "biff.wire.config.load_cli_config",
        "biff.wire.config.load_mcp_config",
        "biff.wire.models.BiffConfig",
        "biff.wire.models.Message",
        "biff.wire.models.UnreadSummary",
        "biff.wire.models.UserSession",
        "biff.wire.models.WallPost",
        "biff.nats_relay.NatsRelay",
        "biff.relay.LocalRelay",
        "biff.daemon.domain.relay_port.Relay",
    }
)


def doclint_findings(returncode: int, output: str) -> list[str]:
    """Retain violations that are incompatible with selective Google-style docs."""
    lines = [line for line in output.splitlines() if line.strip()]
    if returncode == 0 and not lines:
        return []
    if returncode != 1 or not lines:
        return [f"pydoclint failed unexpectedly (exit {returncode}): {output!r}"]

    findings: list[str] = []
    for line in lines:
        match = _DOC_DIAGNOSTIC.fullmatch(line)
        if match is None:
            findings.append(f"Unrecognized pydoclint output: {line}")
            continue
        code, message = int(match[1]), match[2]
        if code == 103:
            # A partial Args section is valid unless it names an unknown parameter.
            if _STALE_ARGS in message or _OMITTED_ARGS not in message:
                findings.append(line)
        elif code not in _OPTIONAL_DOC_CODES:
            findings.append(
                line
                if code in _REQUIRED_DOC_CODES
                else f"Unknown pydoclint code: {line}"
            )
    return findings


def tracker_references(source: str, filename: str) -> list[str]:
    """Find tracker references in Python comments and actual docstrings."""
    prose = [
        (token.start[0], token.string)
        for token in tokenize.generate_tokens(io.StringIO(source).readline)
        if token.type == tokenize.COMMENT
    ]
    prose.extend(
        (node.body[0].lineno, docstring)
        for node in ast.walk(ast.parse(source, filename=filename))
        if (
            isinstance(
                node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef
            )
            and (docstring := ast.get_docstring(node, clean=False)) is not None
        )
    )

    return [
        f"{filename}:{line}: remove tracker reference {match[0]!r} from code prose"
        for line, content in sorted(prose)
        for match in _TRACKER_REFERENCE.finditer(content)
    ]


def missing_api_symbols(inventory: bytes) -> frozenset[str]:
    """Check that the generated Sphinx inventory contains the expected Python API."""
    header, _, _, compression, body = inventory.split(b"\n", 4)
    if header != b"# Sphinx inventory version 2" or b"zlib" not in compression:
        raise ValueError("Expected a version 2 Sphinx inventory")
    published: set[str] = set()
    for line in zlib.decompress(body).decode().splitlines():
        name, role, _, _, _ = line.split(maxsplit=4)
        if role.startswith("py:"):
            published.add(name)
    return _API_SYMBOLS - published


def _raise_walk_error(error: OSError) -> None:
    raise error


def _python_files(root: Path) -> list[Path]:
    if root.is_file() and root.suffix in {".py", ".pyi"}:
        return [root]
    if not root.is_dir():
        raise ValueError(f"Not a Python source path: {root}")
    return sorted(
        directory / name
        for directory, _, names in root.walk(on_error=_raise_walk_error)
        for name in names
        if Path(name).suffix in {".py", ".pyi"}
    )


def _without_fenced_examples(docstring: str) -> str:
    markdown = Markdown(extensions=["fenced_code"])
    fenced_code = markdown.preprocessors["fenced_code_block"]
    lines = fenced_code.run(docstring.split("\n"))
    return "\n".join(line for line in lines if not HTML_PLACEHOLDER_RE.fullmatch(line))


def _uses_only_new(node: ast.ClassDef) -> bool:
    if node.keywords or any(
        not isinstance(base, ast.Name) or base.id != "object" for base in node.bases
    ):
        return False
    for decorator in node.decorator_list:
        # A decorator may synthesize __init__; require a static opt-out.
        if (
            not isinstance(decorator, ast.Call)
            or ast.unparse(decorator.func) not in {"dataclass", "dataclasses.dataclass"}
            or not any(
                keyword.arg == "init"
                and isinstance(keyword.value, ast.Constant)
                and keyword.value.value is False
                for keyword in decorator.keywords
            )
        ):
            return False
    methods = {
        item.name
        for item in node.body
        if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef)
    }
    return "__new__" in methods and "__init__" not in methods


def _argument_doc_findings(path: Path) -> list[str]:
    with tokenize.open(path) as source:
        tree = ast.parse(source.read(), filename=str(path))
    findings: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if not (docstring := ast.get_docstring(node)):
            continue
        docstring = _without_fenced_examples(docstring)
        if len(_ARGS_HEADER.findall(docstring)) > 1:
            findings.append(f"{path}:{node.lineno}: repeated Args section")
            continue
        try:
            params = parse(docstring, style=DocstringStyle.GOOGLE).params
        except ParseError:
            # pydoclint reports malformed sections separately.
            continue
        if isinstance(node, ast.ClassDef) and params and _uses_only_new(node):
            findings.append(
                f"{path}:{node.lineno}: document constructor arguments on __new__"
            )
        seen: set[str] = set()
        for param in params:
            name = param.arg_name.lstrip("*")
            if name in seen:
                findings.append(f"{path}:{node.lineno}: repeated Args entry {name!r}")
            seen.add(name)
    return findings


def _executable(name: str) -> str:
    """Return the absolute path of ``name`` or raise when it is not installed."""
    path = shutil.which(name)
    if path is None:
        msg = f"{name} is not on PATH"
        raise FileNotFoundError(msg)
    return str(Path(path).absolute())


def _sources_with_files(sources: list[Path]) -> tuple[list[Path], list[str]]:
    """Return the files under *sources*, and a finding for each source with none.

    A source that holds no Python file would otherwise vanish from the scan
    whenever another source has files.
    """
    found = {source: _python_files(source) for source in sources}
    empty = [
        f"No Python source files found: {source}"
        for source in found
        if not found[source]
    ]
    return sorted({path for files in found.values() for path in files}), empty


def _doclint_pins() -> tuple[str, str]:
    """Read the standalone linter requirements without importing its parser."""
    with (
        Path(__file__)
        .resolve()
        .parents[1]
        .joinpath("pyproject.toml")
        .open("rb") as config
    ):
        linter, parser = tomllib.load(config)["dependency-groups"]["doclint"]
    return linter, parser


def _check_docstrings(sources: list[Path]) -> list[str]:
    files, empty = _sources_with_files(sources)
    if empty:
        return empty
    # FastMCP's parser and pydoclint's fork share the docstring_parser namespace.
    linter, parser = _doclint_pins()
    result = ProcessRun(
        [
            _executable("uv"),
            "tool",
            "run",
            "--quiet",
            "--from",
            linter,
            "--with",
            parser,
            "pydoclint",
            "--config",
            "pyproject.toml",
            "--quiet",
            "--exclude",
            "",
            "--show-filenames-in-every-violation-message",
            "true",
            *[str(path.resolve()) for path in files],
        ],
        timeout=None,
        env={**os.environ, "RUST_LOG": "error"},
    ).capture_merged_text()
    findings = doclint_findings(result.returncode, result.stdout)
    if not findings:
        for path in files:
            findings.extend(_argument_doc_findings(path))
    return findings


def _check_comments(roots: list[Path]) -> list[str]:
    files, findings = _sources_with_files(roots)
    for path in files:
        with tokenize.open(path) as source:
            findings.extend(tracker_references(source.read(), str(path)))
    return findings


def main() -> int:
    """Run a documentation gate and fail on violations or tool errors."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="gate", required=True)
    commands.add_parser("docstrings").add_argument("sources", nargs="+", type=Path)
    commands.add_parser("comments").add_argument("roots", nargs="+", type=Path)
    commands.add_parser("api").add_argument("inventory", type=Path)
    args = parser.parse_args()
    try:
        if args.gate == "docstrings":
            findings = _check_docstrings(args.sources)
        elif args.gate == "comments":
            findings = _check_comments(args.roots)
        else:
            missing = missing_api_symbols(args.inventory.read_bytes())
            findings = [
                f"Missing generated API entry: {name}" for name in sorted(missing)
            ]
    except (OSError, SyntaxError, ValueError, tokenize.TokenError, zlib.error) as error:
        findings = [str(error)]
    for finding in findings:
        sys.stderr.write(finding.replace("\r", r"\r").replace("\n", r"\n") + "\n")
    return int(bool(findings))


if __name__ == "__main__":
    raise SystemExit(main())
