"""Exercise machine profile management without activating a repository."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from typer.testing import CliRunner

from biff.__main__ import app
from biff.cli.proxy_install import ProxyInstaller
from biff.wire.process_run import ProcessRun


@pytest.mark.parametrize(
    ("version", "supported"),
    [("0.6.99", False), ("v0.7.0", True), ("1.0.0", True), ("dev", True), ("", False)],
)
def test_version_floor(version: str, *, supported: bool) -> None:
    assert ProxyInstaller._compatible(f"mcp-proxy {version}") is supported


@pytest.fixture
def profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path))
    proxy = tmp_path / "mcp-proxy"
    proxy.write_text(
        '#!/bin/sh\nif [ "$1" = --version ]; then echo mcp-proxy 0.7.0; exit; fi\n'
        'test "$3 $4 $5" = "--profile-version 1 --check-config"\n'
    )
    proxy.chmod(0o700)
    return tmp_path / ".punt-labs/mcp-proxy/biff.toml"


@pytest.mark.parametrize(
    ("root", "mode", "expected"),
    [(0o700, 0o775, 0), (0o755, 0o775, 1), (0o700, 0o777, 1)],
)
def test_shared_proxy_directory(
    profile: Path, root: int, mode: int, expected: int
) -> None:
    profile.parent.mkdir(parents=True)
    profile.parent.parent.chmod(root)
    profile.parent.chmod(mode)
    if expected:
        with pytest.raises(ValueError, match="unsafe configuration directory"):
            ProxyInstaller.verify_directory(profile.parent)
        return
    sibling = profile.with_name("quarry.toml")
    sibling.write_bytes(b"preserve")
    runner = CliRunner()
    result = runner.invoke(app, ["proxy-profile", "install"])
    assert result.exit_code == expected, result.output
    assert sibling.read_bytes() == b"preserve"
    assert profile.parent.stat().st_mode & 0o777 == mode
    assert runner.invoke(app, ["proxy-profile", "check"]).exit_code == 0


def test_profile_lifecycle(profile: Path, tmp_path: Path) -> None:
    runner = CliRunner()
    install = ["proxy-profile", "install"]
    result = runner.invoke(app, install)
    assert result.exit_code == 0, result.output
    original = profile.read_bytes()
    settings = tomllib.loads(original.decode())["biff"]
    assert settings["proof_namespace"] == "biffd"
    assert settings["hooks"] == "http"
    assert profile.stat().st_mode & 0o777 == 0o600
    assert profile.parent.stat().st_mode & 0o777 == 0o700
    other = profile.with_name("other.toml")
    other.write_text("preserve")
    profile.chmod(0o644)
    assert runner.invoke(app, install).exit_code == 0
    assert profile.stat().st_mode & 0o777 == 0o600
    for name in ("one", "two"):
        root = tmp_path / name
        root.mkdir()
        assert runner.invoke(app, [*install, "--worktree", str(root)]).exit_code == 0
    assert len(list(profile.parent.glob("biff-dev-*.toml"))) == 2
    profile.write_bytes(original + b"# stale\n")
    assert runner.invoke(app, install).exit_code == 0
    assert profile.read_bytes() == original
    assert runner.invoke(app, ["proxy-profile", "rollback"]).exit_code == 0
    assert profile.read_bytes() == original + b"# stale\n"
    assert runner.invoke(app, ["proxy-profile", "remove"]).exit_code == 0
    assert not profile.exists()
    assert other.read_text() == "preserve"


def test_refuse_foreign_profile(profile: Path) -> None:
    profile.parent.mkdir(parents=True)
    profile.write_text("personal")
    for action in ("install", "remove"):
        assert CliRunner().invoke(app, ["proxy-profile", action]).exit_code == 1
        assert profile.read_text() == "personal"


@pytest.mark.parametrize("suffix", [".previous", ".toml"])
def test_check_requires_private_files(profile: Path, suffix: str) -> None:
    runner = CliRunner()
    install = ["proxy-profile", "install"]
    assert runner.invoke(app, install).exit_code == 0
    exposed = profile.with_suffix(suffix)
    exposed.write_bytes(profile.read_bytes())
    exposed.chmod(0o644)
    assert runner.invoke(app, ["proxy-profile", "check"]).exit_code == 1
    assert runner.invoke(app, install).exit_code == 0
    assert exposed.stat().st_mode & 0o777 == 0o600


def test_reject_incompatible_proxy(profile: Path, tmp_path: Path) -> None:
    (tmp_path / "mcp-proxy").write_text("#!/bin/sh\necho mcp-proxy 0.6.0\n")
    result = CliRunner().invoke(app, ["proxy-profile", "install"])
    assert result.exit_code == 1
    assert "0.7.0" in result.output
    assert not profile.exists()


def test_rejected_upgrade_leaves_the_new_profile_for_a_rerun(
    profile: Path, tmp_path: Path
) -> None:
    runner = CliRunner()
    install = ["proxy-profile", "install"]
    assert runner.invoke(app, install).exit_code == 0
    previous = profile.read_bytes() + b"# previous\n"
    profile.write_bytes(previous)
    (tmp_path / "mcp-proxy").write_text(
        '#!/bin/sh\ntest "$1" = --version || exit 1\necho mcp-proxy 0.7.0\n'
    )
    assert runner.invoke(app, install).exit_code == 1
    assert profile.read_bytes() != previous
    assert profile.with_suffix(".previous").read_bytes() == previous


def test_uninstall_attempts_profile_cleanup_after_service_failure(
    profile: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("biff.cli.install.MachineScope.deprovision", lambda: True)
    runner = CliRunner()
    assert runner.invoke(app, ["proxy-profile", "install"]).exit_code == 0
    assert runner.invoke(app, ["uninstall"]).exit_code == 1
    assert not profile.exists()


def test_symlink_is_never_followed(profile: Path, tmp_path: Path) -> None:
    profile.parent.mkdir(parents=True)
    target = tmp_path / "personal"
    target.write_text("# Managed by biff proxy-profile\n")
    profile.symlink_to(target)
    for action in ("install", "remove", "rollback", "check"):
        assert CliRunner().invoke(app, ["proxy-profile", action]).exit_code == 1
        assert profile.is_symlink()
        assert target.read_text() == "# Managed by biff proxy-profile\n"


def test_marketplace_update_requires_profile_before_proxy(
    profile: Path, tmp_path: Path
) -> None:
    launch = Path(__file__).parents[1] / "plugin/hooks/proxy-launch.sh"
    command = ProcessRun(
        (str(launch), "--config", "biff", "--profile-version", "1"),
        stdin="request\n",
        timeout=5,
    )
    proxy = tmp_path / "mcp-proxy"
    proxy.write_text('#!/bin/sh\nread -r line\necho "$line"\n')
    assert command.capture_text().returncode != 0
    cli = tmp_path / "biff"
    cli.write_text(
        '#!/bin/sh\ntest "$*" = "proxy-profile install" || exit 1\n'
        'echo installed >&1\n: > "$HOME/.punt-labs/mcp-proxy/biff.toml"\n'
    )
    cli.chmod(0o700)
    profile.parent.mkdir(parents=True, exist_ok=True)
    result = command.capture_text()
    assert result.returncode == 0
    assert result.stdout == "request\n"
    assert profile.exists()
