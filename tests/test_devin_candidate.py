"""Exercise the candidate input check without rebuilding or touching the worktree."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize("tree", ["devin-plugin", "plugins/devin", "plugins/opencode"])
def test_devin_archive_rejects_dirty_tree(tmp_path: Path, tree: str) -> None:
    shutil.copyfile(Path(__file__).parents[1] / "Makefile", tmp_path / "Makefile")

    def run(*args: str, ok: bool = True) -> None:
        result = subprocess.run(  # noqa: S603
            args, cwd=tmp_path, capture_output=True, text=True, check=False
        )
        assert (result.returncode == 0) == ok, result.stderr
        if not ok:
            assert "Devin candidate inputs" in result.stderr

    check = ("make", "check-devin-inputs")
    run(*check, ok=False)
    run("git", "init", "-q")
    target = tmp_path / tree / "sample"
    target.parent.mkdir(parents=True)
    target.write_text("first\n")
    run(*check, ok=False)
    run("git", "add", tree)
    run(*check, ok=False)
    run(
        "git",
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=t@example.org",
        "commit",
        "-qm",
        "candidate",
    )
    (tmp_path / "scratch").touch()
    run(*check)
    target.write_text("changed\n")
    run(*check, ok=False)
