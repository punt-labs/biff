"""Extend the merge base's layer table with the modules a pull request adds.

The design ratchet measures layers against the merge base's table when a reviewed
``layers-policy-change`` label is set, so a relabel does not read as new findings.
A pull request that moves modules gives them new names, and the base table does
not list them, so each would read as an unlayered module.  This adds every prefix
in a layer the base also defines that the head lists and the base table does not,
under the layer the head puts it in, and leaves every prefix the base already
lists where the base has it.

Usage: ``base_layers.py BASE_PYPROJECT HEAD_PYPROJECT`` rewrites the first file.
``base_layers.py --commit BASE_REV HEAD_PYPROJECT`` prints a commit that is
``BASE_REV`` with its ``pyproject.toml`` extended the same way, for a tool that
reads the base table from a git revision.
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, cast

from biff.wire.process_run import ProcessRun

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

__all__ = ["extend", "main", "synthetic_base"]


def _layers(text: str) -> dict[str, list[str]]:
    """Return each layer's prefixes from a ``pyproject.toml`` text."""
    tool = cast("dict[str, object]", tomllib.loads(text).get("tool", {}))
    ratchet = cast("dict[str, object]", tool.get("oo-ratchet", {}))
    layers = cast("dict[str, dict[str, list[str]]]", ratchet.get("layers", {}))
    return {name: list(table.get("prefixes", [])) for name, table in layers.items()}


def extend(base: str, head: str, existing: Iterable[str] = ()) -> str:
    """Return *base* with the prefixes only *head* lists added to their layers.

    A prefix that covers a module in *existing* (the base's modules, named as
    layer prefixes are) would relabel that module in the base's own table, which
    hides the relabel from the check, so it raises instead.
    """
    existing = tuple(existing)
    known = {p for prefixes in _layers(base).values() for p in prefixes}
    lines = base.splitlines(keepends=True)
    for layer, prefixes in _layers(head).items():
        header = f"[tool.oo-ratchet.layers.{layer}]\n"
        if header not in lines:
            continue
        start = lines.index(header)
        opener = next(
            i for i in range(start, len(lines)) if lines[i].startswith("prefixes = [")
        )
        new = [p for p in prefixes if p not in known]
        for prefix in new:
            if any(m == prefix or m.startswith(prefix + ".") for m in existing):
                msg = f"head prefix {prefix!r} covers a module that exists at the base"
                raise ValueError(msg)
        added = [f'    "{p}",\n' for p in new]
        lines[opener + 1 : opener + 1] = added
    return "".join(lines)


def _git(args: Sequence[str], env: dict[str, str], stdin: str | None = None) -> str:
    """Run one git command and return its output without the trailing newline."""
    done = ProcessRun(["git", *args], timeout=60.0, env=env, stdin=stdin).capture_text()
    if done.returncode != 0:
        msg = f"git {' '.join(args)} failed ({done.returncode}): {done.stderr.strip()}"
        raise RuntimeError(msg)
    return done.stdout.rstrip("\n")


def _modules_at(rev: str) -> list[str]:
    """Return the modules of the tree at *rev*, named as layer prefixes are."""
    names = _git(["ls-tree", "-r", "--name-only", rev], dict(os.environ)).splitlines()
    found: list[str] = []
    for name in names:
        match = re.search(r"(?:^|/)src/biff/(.+)\.py$", name)
        if match:
            found.append(match.group(1).removesuffix("/__init__").replace("/", "."))
    return found


def synthetic_base(rev: str, head: str) -> str:
    """Return a commit that is *rev* with its ``pyproject.toml`` extended by *head*.

    Built with plumbing in a throwaway index, so the work tree and the real index
    are untouched.
    """
    plain = dict(os.environ)
    base = _git(["show", f"{rev}:pyproject.toml"], plain)
    blob = _git(
        ["hash-object", "-w", "--stdin"],
        plain,
        extend(base + "\n", head, _modules_at(rev)),
    )
    with tempfile.TemporaryDirectory() as scratch:
        env = {**plain, "GIT_INDEX_FILE": str(Path(scratch) / "index")}
        _git(["read-tree", rev], env)
        _git(["update-index", "--cacheinfo", f"100644,{blob},pyproject.toml"], env)
        tree = _git(["write-tree"], env)
    who = {
        "GIT_AUTHOR_NAME": "base-layers",
        "GIT_AUTHOR_EMAIL": "base-layers@localhost",
        "GIT_COMMITTER_NAME": "base-layers",
        "GIT_COMMITTER_EMAIL": "base-layers@localhost",
    }
    message = "merge base with the layer prefixes the change adds"
    return _git(
        ["commit-tree", "--no-gpg-sign", tree, "-p", rev, "-m", message],
        {**plain, **who},
    )


def main(argv: Sequence[str]) -> int:
    """Rewrite the base table ``argv[1]`` using the head table ``argv[2]``."""
    if len(argv) < 3 or (argv[1] == "--commit" and len(argv) != 4):
        sys.stderr.write(
            "usage: base_layers.py BASE_FILE HEAD_FILE | --commit REV HEAD_FILE\n"
        )
        return 2
    if argv[1] == "--commit":
        sys.stdout.write(synthetic_base(argv[2], Path(argv[3]).read_text()) + "\n")
        return 0
    target = Path(argv[1])
    target.write_text(extend(target.read_text(), Path(argv[2]).read_text()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
