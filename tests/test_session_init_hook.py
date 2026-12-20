"""SessionStart hands biff a checkout whose markers the shell cannot read.

The shell gate cannot tell an unreadable marker from an absent one, and only
the daemon can tell the session which path it cannot read, so the two
SessionStart scripts run ``mcp-proxy`` then.  Every other hook treats such a
checkout as off and starts nothing.  These tests run the real scripts under a
temporary ``PATH`` whose ``mcp-proxy`` records its call.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from biff.wire.process_run import ProcessRun

_HOOKS = Path(__file__).resolve().parents[1] / "plugin" / "hooks"
_SESSION_START = ["session-init.sh", "session-resume.sh"]


@pytest.mark.parametrize("missing", [False, True])
def test_guard_blocks_when_proxy_unavailable(tmp_path: Path, *, missing: bool) -> None:
    repo, markers = _repo(tmp_path)
    (markers / "enabled").touch()
    if not missing:
        stub = tmp_path / "mcp-proxy"
        stub.write_text("#!/bin/sh\ncat\ncat >&2\nexit 42\n")
        stub.chmod(0o700)
    gate = ProcessRun(
        [str(_HOOKS / "pre-tool-gate.sh")],
        cwd=repo,
        stdin="private",
        env={"HOME": str(tmp_path), "PATH": f"{tmp_path}:/usr/bin:/bin"},
        timeout=5,
    )
    result = gate.capture_text()
    assert result.returncode == 2
    assert result.stdout == ""
    assert "biff doctor" in result.stderr and "private" not in result.stderr
    (markers / "enabled").unlink()
    assert gate.capture_text().returncode == 0


@pytest.mark.parametrize("script", _SESSION_START)
def test_failed_startup_warns_without_exposing_payload(
    tmp_path: Path, script: str
) -> None:
    repo, markers = _repo(tmp_path)
    (markers / "enabled").touch()
    stub = tmp_path / "mcp-proxy"
    stub.write_text("#!/bin/sh\ncat >&2\nexit 42\n")
    stub.chmod(0o700)
    result = ProcessRun(
        [str(_HOOKS / script)],
        cwd=repo,
        stdin="private",
        env={"HOME": str(tmp_path), "PATH": f"{tmp_path}:/usr/bin:/bin"},
        timeout=5,
    ).capture_text()
    assert result.returncode == 0
    assert "biff doctor" in result.stderr and "private" not in result.stderr


def _repo(tmp_path: Path) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "--quiet", str(repo)], check=True)  # noqa: S603, S607
    biff = repo / ".punt-labs" / "biff"
    biff.mkdir(parents=True)
    return repo, biff


def _ran_hook(tmp_path: Path, repo: Path, script: str) -> bool:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    record = tmp_path / "called"
    stub = bin_dir / "mcp-proxy"
    stub.write_text(f'#!/usr/bin/env bash\necho "$@" > "{record}"\n')
    stub.chmod(0o755)
    env = dict(os.environ)
    env["PATH"] = f"{bin_dir}{os.pathsep}{env['PATH']}"
    env["HOME"] = str(tmp_path)
    subprocess.run(  # noqa: S603
        [str(_HOOKS / script)], cwd=repo, env=env, input="{}", text=True, check=True
    )
    if not record.exists():
        return False
    event = (
        "session-start" if script == "session-init.sh" else script.removesuffix(".sh")
    )
    expected = f"--config biff --profile-version 1 --hook {event}"
    assert record.read_text().strip() == expected
    return True


@pytest.mark.parametrize("script", _SESSION_START)
@pytest.mark.parametrize("unsearchable", [".punt-labs", ".punt-labs/biff"])
def test_an_unsearchable_marker_directory_reaches_proxy(
    tmp_path: Path, script: str, unsearchable: str
) -> None:
    repo, biff = _repo(tmp_path)
    (biff / "enabled").write_text("")
    (repo / unsearchable).chmod(0)
    try:
        assert _ran_hook(tmp_path, repo, script)
    finally:
        (repo / unsearchable).chmod(0o755)


def test_another_hook_treats_an_unsearchable_checkout_as_off(tmp_path: Path) -> None:
    repo, biff = _repo(tmp_path)
    (biff / "enabled").write_text("")
    biff.chmod(0)
    try:
        assert not _ran_hook(tmp_path, repo, "post-bash.sh")
    finally:
        biff.chmod(0o755)


@pytest.mark.parametrize("script", _SESSION_START)
def test_a_file_where_a_marker_directory_goes_is_not_unreadable(
    tmp_path: Path, script: str
) -> None:
    repo = _repo(tmp_path)[0]
    (repo / ".punt-labs" / "local").write_text("")
    (repo / ".punt-labs" / "local").chmod(0o644)

    assert not _ran_hook(tmp_path, repo, script)


@pytest.mark.parametrize("script", _SESSION_START)
def test_a_checkout_without_markers_never_reaches_proxy(
    tmp_path: Path, script: str
) -> None:
    repo = _repo(tmp_path)[0]

    assert not _ran_hook(tmp_path, repo, script)


@pytest.mark.parametrize("script", _SESSION_START)
def test_an_enabled_checkout_reaches_proxy(tmp_path: Path, script: str) -> None:
    repo, biff = _repo(tmp_path)
    (biff / "enabled").write_text("")

    assert _ran_hook(tmp_path, repo, script)
