"""Restart the installed CLI after a proxy kills its installer."""

from __future__ import annotations

import signal
import subprocess
import sys
from pathlib import Path

import pytest

from biff.wire.process_run import ProcessRun

HEADER = b"# Managed by biff proxy-profile\n"
OLD = HEADER + b"# previous installation\n"
BACKUP = HEADER + b"# backup\n"


def install(home: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return ProcessRun(
        [str(Path(sys.executable).with_name("biff")), "install", *args],
        cwd=home,
        env={"HOME": str(home), "PATH": str(home)},
        timeout=15,
    ).capture_text()


def crash(home: Path) -> None:
    claude = home / "claude"
    claude.write_text(
        '#!/bin/sh\ncase "$1" in\n--version) echo "2.1.353 (Claude Code)";;\n'
        'plugin) echo "[]";;\nesac\n'
    )
    claude.chmod(0o700)
    proxy = home / "mcp-proxy"
    proxy.write_text(
        '#!/bin/sh\nif [ "$1" = --version ]; then echo mcp-proxy 0.7.0; exit; fi\n'
        'test "$5" = --check-config || exit 2\n'
        'test -s "$HOME/.punt-labs/mcp-proxy/biff.toml" || exit 3\n'
        'kill -9 "$PPID"\n'
    )
    proxy.chmod(0o700)
    result = install(home, "--plugins", "claude")
    assert result.returncode == -signal.SIGKILL, result.stderr


@pytest.mark.subprocess
@pytest.mark.parametrize("present", [False, True])
def test_restart(tmp_path: Path, *, present: bool) -> None:
    profile = tmp_path / ".punt-labs/mcp-proxy/biff.toml"
    backup = profile.with_suffix(".previous")
    if present:
        profile.parent.parent.mkdir(mode=0o700)
        profile.parent.mkdir(mode=0o700)
        profile.write_bytes(OLD)
        backup.write_bytes(BACKUP)
    crash(tmp_path)
    installed = profile.read_bytes()
    assert installed != OLD
    assert install(tmp_path, "--plugins", "none", "--dry-run").returncode == 0
    assert profile.read_bytes() == installed
    result = install(tmp_path, "--recover")
    assert result.returncode == 0, result
    if present:
        assert profile.read_bytes() == OLD
        assert backup.read_bytes() == BACKUP
    else:
        assert not profile.exists()
        assert not backup.exists()
    before = {p: p.stat().st_ctime_ns for p in profile.parent.iterdir()}
    assert install(tmp_path, "--recover").returncode == 0
    assert before == {p: p.stat().st_ctime_ns for p in profile.parent.iterdir()}
