"""Choose default-tier tests from the staged Git paths."""

from __future__ import annotations

import ast
import os
import shutil
import sys
from pathlib import Path

import pytest

from biff.wire.process_run import ProcessRun

_SHARED = frozenset(
    {
        Path("Makefile"),
        Path("pyproject.toml"),
        Path("tests/conftest.py"),
        Path("tools/test_changed.py"),
        Path("tools/test_quarantine.py"),
        Path("uv.lock"),
    }
)


def _is_source(path: Path) -> bool:
    """Return whether ``path`` is under a ``biff`` namespace source directory."""
    return path.is_relative_to("src/biff") or (
        path.parts[0] == "packages" and path.parts[2:4] == ("src", "biff")
    )


def _is_test(path: Path) -> bool:
    """Return whether ``path`` is under a ``tests`` directory of any distribution."""
    return path.is_relative_to("tests") or (
        path.parts[0] == "packages" and path.parts[2:3] == ("tests",)
    )


def _module(path: Path) -> str:
    """Return the dotted module a source path defines."""
    parts = path.with_suffix("").parts
    return ".".join(parts[parts.index("src") + 1 :])


def _imports(path: Path) -> set[str]:
    imported: set[str] = set()
    for node in ast.walk(ast.parse(path.read_bytes())):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.add(node.module)
            imported.update(f"{node.module}.{alias.name}" for alias in node.names)
    return imported


def _importers(root: Path, source: set[Path]) -> set[Path] | None:
    modules = {_module(path) for path in source}
    packages = {
        ".".join(parts[:depth])
        for module in modules
        for parts in [module.split(".")]
        for depth in range(1, len(parts))
    }
    matched: set[str] = set()
    tests: set[Path] = set()
    for path in sorted(
        {*root.glob("tests/**/test_*.py"), *root.glob("packages/*/tests/**/test_*.py")}
    ):
        imports = _imports(path)
        matched.update(imports & modules)
        if imports & (modules | packages):
            tests.add(path.relative_to(root))
    return tests if matched == modules else None


def select_tests(root: Path, staged: set[Path]) -> list[Path] | None:
    """Return test paths to run, or None for the whole default tier."""
    if staged & _SHARED or any(
        path.parts[0] in {".githooks", ".github", "tools"} for path in staged
    ):
        return None
    source = {path for path in staged if _is_source(path)}
    changed_tests = {path for path in staged if _is_test(path)}
    tests = {
        path
        for path in changed_tests
        if path.match("test_*.py") and (root / path).is_file()
    }
    if changed_tests - tests or any(
        path.suffix != ".py" or path.name == "__init__.py" for path in source
    ):
        return None
    if source:
        importers = _importers(root, source)
        if importers is None:
            return None
        tests |= importers
    if any(path.parts[0] == "scripts" or path.name == "install.sh" for path in staged):
        return None
    return sorted(tests)


def main() -> int:
    """Run the affected subset with pytest's default marker filter."""
    git = shutil.which("git")
    if git is None:
        msg = "git is not on PATH"
        raise FileNotFoundError(msg)
    listing = ProcessRun(
        [
            str(Path(git).absolute()),
            "diff",
            "--cached",
            "--no-renames",
            "--name-only",
            "-z",
        ],
        timeout=None,
    ).capture_bytes()
    if listing.returncode:
        sys.stderr.buffer.write(listing.stderr)
    listing.check_returncode()
    names = listing.stdout
    selected = select_tests(
        Path.cwd(), {Path(os.fsdecode(name)) for name in names.split(b"\0") if name}
    )
    if selected == []:
        return 0
    command = [sys.executable, "-m", "pytest"]
    code = ProcessRun(
        [*command, *(str(path) for path in selected or [])], timeout=None
    ).exit_status()
    if selected is not None and code == pytest.ExitCode.NO_TESTS_COLLECTED:
        # Only opt-in cases were affected. The default gate still has to run.
        return ProcessRun(command, timeout=None).exit_status()
    return code


if __name__ == "__main__":
    sys.exit(main())
