"""The profiles and preferences install writes, and what a failure leaves."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from importlib.metadata import version as pkg_version
from pathlib import Path

import pytest
from typer.testing import CliRunner

from biff.__main__ import app
from biff.cli import proxy_install
from biff.cli.admin import AdminCommands
from biff.wire.process_run import ProcessRun
from tests.test_harness_install import URL, stub_current_claude

HEADER = b"# Managed by biff proxy-profile\n"
OLD = HEADER + b"# previous installation\n"
BACKUP = HEADER + b"# backup\n"
PROFILE = Path(".punt-labs/mcp-proxy/biff.toml")
DEVIN = Path(".punt-labs/mcp-proxy/devin.toml")
SAVED = Path(".punt-labs/biff/excluded-plugins")

CLAUDE = (
    '#!/bin/sh\ncase "$1" in\n--version) echo "2.1.353 (Claude Code)";;\n'
    'plugin) echo "[]";;\nesac\n'
)


def installed_claude() -> str:
    """A claude whose plugin inventory already holds the current Biff plugin."""
    market = json.dumps([{"name": "punt-labs", "url": URL}])
    row = json.dumps(
        [
            {
                "id": "biff@punt-labs",
                "scope": "user",
                "version": pkg_version("punt-biff-claude-code"),
                "enabled": True,
            }
        ]
    )
    return (
        '#!/bin/sh\ncase "$1" in\n--version) echo "2.1.353 (Claude Code)";;\n'
        f"plugin) case \"$2\" in marketplace) echo '{market}';; "
        f"list) echo '{row}';; esac;;\nesac\n"
    )


def install(home: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return ProcessRun(
        [str(Path(sys.executable).with_name("biff")), "install", *args],
        cwd=home,
        env={"HOME": str(home), "PATH": str(home)},
        timeout=15,
    ).capture_text()


def script(path: Path, body: str) -> None:
    path.write_text(body)
    path.chmod(0o700)


def proxy_stub(home: Path, tail: str) -> None:
    script(
        home / "mcp-proxy",
        '#!/bin/sh\nif [ "$1" = --version ]; then echo mcp-proxy 0.7.0; exit; fi\n'
        f"{tail}",
    )


def executable(name: str) -> str:
    return f"/usr/bin/{name}"


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path))
    proxy_install.provision_home()
    profile = tmp_path / PROFILE
    profile.parent.mkdir(mode=0o700)
    profile.write_bytes(OLD)
    profile.with_suffix(".previous").write_bytes(BACKUP)
    (tmp_path / SAVED).write_bytes(b"pi")
    return tmp_path


@pytest.mark.subprocess
def test_a_killed_install_leaves_its_profile_and_a_rerun_completes(
    tmp_path: Path,
) -> None:
    script(tmp_path / "claude", CLAUDE)
    proxy_stub(
        tmp_path,
        'test "$5" = --check-config || exit 2\nkill -9 "$PPID"\n',
    )
    killed = install(tmp_path, "--plugins", "claude")
    assert killed.returncode == -signal.SIGKILL, killed.stderr
    profile = tmp_path / PROFILE
    published = profile.read_bytes()
    assert published.startswith(HEADER)
    assert not (tmp_path / SAVED).exists()
    script(tmp_path / "claude", installed_claude())
    registry = tmp_path / ".claude/plugins/installed_plugins.json"
    registry.parent.mkdir(parents=True)
    current = pkg_version("punt-biff-claude-code")
    registry.write_text(
        json.dumps({"plugins": {"biff@punt-labs": [{"version": current}]}})
    )
    proxy_stub(
        tmp_path,
        'case "$5" in\n--check-config) exit 0;;\n'
        '--hook) printf \'{"hookSpecificOutput":{"updatedInput":{"_caller":'
        '{"session_id":"%s","agent_id":"%s"}}}}\' '
        '"$CLAUDE_CODE_SESSION_ID" "$CLAUDE_PID";;\n*) exit 2;;\nesac\n',
    )
    rerun = install(tmp_path, "--plugins", "claude")
    assert rerun.returncode == 0, rerun.stdout + rerun.stderr
    assert profile.read_bytes() == published
    assert (tmp_path / SAVED).read_bytes() == b"devin,pi,opencode"


def test_a_repeat_install_changes_no_file(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("shutil.which", executable)
    stub_current_claude(monkeypatch)
    paths = (home / PROFILE, (home / PROFILE).with_suffix(".previous"), home / SAVED)
    for attempt in range(2):
        before = [p.stat().st_ctime_ns for p in paths]
        result = CliRunner().invoke(app, ["install", "--plugins", "claude"])
        assert result.exit_code == 0, result.output
        if attempt:
            assert before == [p.stat().st_ctime_ns for p in paths]


def test_a_failed_diagnosis_keeps_the_profile_and_skips_the_preferences(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def reject(_user: str | None, *, claude: bool) -> None:
        assert claude
        raise RuntimeError("diagnostic failure")

    monkeypatch.setattr("shutil.which", executable)
    stub_current_claude(monkeypatch)
    monkeypatch.setattr(AdminCommands, "diagnose", reject)
    result = CliRunner().invoke(app, ["install", "--plugins", "claude"])
    assert result.exit_code == 1 and "diagnostic failure" in result.output
    profile = home / PROFILE
    assert profile.read_bytes() != OLD
    assert profile.with_suffix(".previous").read_bytes() == OLD
    assert (home / SAVED).read_bytes() == b"pi"


@pytest.mark.parametrize("edit", [False, True])
def test_a_rejected_profile_stays_in_place_and_the_replaced_one_is_kept(
    home: Path, *, edit: bool
) -> None:
    script(home / "claude", CLAUDE)
    mutation = 'echo edited > "$HOME/.punt-labs/mcp-proxy/biff.toml"\n' if edit else ""
    proxy_stub(home, f"{mutation}exit 1\n")
    result = CliRunner().invoke(app, ["install", "--plugins", "claude"])
    assert result.exit_code == 1, result.output
    published = (home / PROFILE).read_bytes()
    assert published == b"edited\n" if edit else published.startswith(HEADER)
    assert (home / PROFILE).with_suffix(".previous").read_bytes() == OLD


def test_an_unmanaged_profile_is_refused_and_left_alone(home: Path) -> None:
    script(home / "claude", CLAUDE)
    proxy_stub(home, "exit 0\n")
    (home / PROFILE).write_bytes(b"mine")
    result = CliRunner().invoke(app, ["install", "--plugins", "claude"])
    assert result.exit_code == 1
    assert "unmanaged" in result.output
    assert (home / PROFILE).read_bytes() == b"mine"


def test_a_symlinked_profile_is_refused_and_left_alone(home: Path) -> None:
    script(home / "claude", CLAUDE)
    proxy_stub(home, "exit 0\n")
    target = (home / PROFILE).rename(home / "outside")
    (home / PROFILE).symlink_to(target)
    result = CliRunner().invoke(app, ["install", "--plugins", "claude"])
    assert result.exit_code == 1
    assert (home / PROFILE).is_symlink()
    assert target.read_bytes() == OLD


def test_writers_exclude_each_other(home: Path) -> None:
    with proxy_install.exclusive():
        for args in (["install"], ["proxy-profile", "remove"], ["uninstall"]):
            result = CliRunner().invoke(app, args)
            assert result.exit_code == 1
            assert "another Biff" in result.output
    assert (home / PROFILE).read_bytes() == OLD


def test_create_devin_writes_the_shipped_profile_once(home: Path) -> None:
    path = home / DEVIN
    proxy_install.create_devin()
    created = path.stat()
    assert created.st_mode & 0o777 == 0o600
    assert path.read_bytes() == proxy_install.check_devin(required=True)
    proxy_install.create_devin()
    assert path.stat().st_ino == created.st_ino
    assert sorted(p.name for p in path.parent.iterdir()) == [
        "biff.previous",
        "biff.toml",
        "devin.toml",
    ]


def test_create_devin_refuses_a_foreign_profile(home: Path) -> None:
    path = home / DEVIN
    path.write_bytes(b"another tool")
    with pytest.raises(ValueError, match=r"unexpected devin\.toml"):
        proxy_install.create_devin()
    assert path.read_bytes() == b"another tool"


def test_create_devin_leaves_a_staged_link_that_a_rerun_finishes(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    link = os.link

    def stop(*args: object, **kwargs: object) -> None:
        link(*args, **kwargs)  # type: ignore[arg-type]
        raise OSError("interrupted after linking")

    monkeypatch.setattr(os, "link", stop)
    with pytest.raises(OSError, match="interrupted"):
        proxy_install.create_devin()
    monkeypatch.undo()
    monkeypatch.setenv("HOME", str(home))
    path = home / DEVIN
    assert path.read_bytes() == proxy_install.check_devin(required=True)
