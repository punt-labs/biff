"""The SessionStart script hands biff a checkout whose markers it cannot read.

The shell gate cannot tell an unreadable marker from an absent one, and only
``biff-hook`` can tell the session which path it cannot read, so the script runs
``biff-hook`` then rather than exiting as if biff were off.  These tests run the
real script under a temporary ``PATH`` whose ``biff-hook`` records its call.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

_HOOK = Path(__file__).resolve().parents[1] / "plugin" / "hooks" / "session-init.sh"


def _repo(tmp_path: Path) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "--quiet", str(repo)], check=True)  # noqa: S603, S607
    biff = repo / ".punt-labs" / "biff"
    biff.mkdir(parents=True)
    return repo, biff


def _ran_hook(tmp_path: Path, repo: Path) -> bool:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    record = tmp_path / "called"
    stub = bin_dir / "biff-hook"
    stub.write_text(f'#!/usr/bin/env bash\ntouch "{record}"\n')
    stub.chmod(0o755)
    env = dict(os.environ)
    env["PATH"] = f"{bin_dir}{os.pathsep}{env['PATH']}"
    env["HOME"] = str(tmp_path)
    subprocess.run(  # noqa: S603
        [str(_HOOK)], cwd=repo, env=env, input="{}", text=True, check=True
    )
    return record.exists()


def test_an_unsearchable_marker_directory_reaches_biff_hook(tmp_path: Path) -> None:
    repo, biff = _repo(tmp_path)
    (biff / "enabled").write_text("")
    biff.chmod(0)
    try:
        assert _ran_hook(tmp_path, repo)
    finally:
        biff.chmod(0o755)


def test_a_checkout_without_markers_never_reaches_biff_hook(tmp_path: Path) -> None:
    repo = _repo(tmp_path)[0]

    assert not _ran_hook(tmp_path, repo)


def test_an_enabled_checkout_reaches_biff_hook(tmp_path: Path) -> None:
    repo, biff = _repo(tmp_path)
    (biff / "enabled").write_text("")

    assert _ran_hook(tmp_path, repo)
