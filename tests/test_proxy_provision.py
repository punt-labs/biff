"""Exercise bridge dependency installation in a disposable home and PATH."""

from __future__ import annotations

import os
import platform
from collections.abc import Callable
from hashlib import sha256
from pathlib import Path

import pytest
import typer

from biff.cli import proxy_install
from biff.cli.install import Host, MachineScope
from biff.cli.proxy_upgrade import ProxyUpgrade

_BINARY = b"#!/bin/sh\necho mcp-proxy 0.7.0\n"


def _command(path: Path, body: str) -> None:
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o700)


@pytest.fixture
def proxy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    dest = tmp_path / ".local/bin/mcp-proxy"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", f"{tmp_path}:{dest.parent}")
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    monkeypatch.setattr(platform, "machine", lambda: "x86_64")
    return dest


def test_plan_does_not_install(proxy: Path, tmp_path: Path) -> None:
    _command(tmp_path / "brew", 'echo invoked > "$HOME/log"')
    assert MachineScope.proxy_check(Host("claude")) == ""
    assert not (tmp_path / "log").exists()
    assert not proxy.parent.exists()


def test_plan_rejects_unusable_destination(
    proxy: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(platform, "system", lambda: "FreeBSD")
    assert "Homebrew" in MachineScope.proxy_check(Host("claude"))
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    monkeypatch.setenv("PATH", str(Path.home()))
    assert "PATH" in MachineScope.proxy_check(Host("claude"))
    assert not proxy.parent.exists()


def test_keep_independent_proxy(proxy: Path, tmp_path: Path) -> None:
    existing = tmp_path / "mcp-proxy"
    _command(existing, "echo mcp-proxy 1.2.3")
    before = existing.stat()
    MachineScope.ensure_proxy()
    assert existing.stat().st_ino == before.st_ino
    assert not proxy.exists()
    _command(existing, "echo mcp-proxy 0.6.0")
    assert "blocked" in MachineScope.proxy_check(Host("pi"))
    with pytest.raises(typer.Exit):
        MachineScope.ensure_proxy()
    assert "0.6.0" in existing.read_text()
    assert not proxy.exists()


def test_brew_preferred(proxy: Path, tmp_path: Path) -> None:
    _command(
        tmp_path / "brew",
        'echo "$*" >> "$HOME/log"\n/bin/cp "$HOME/asset" "$HOME/mcp-proxy"',
    )
    _command(tmp_path / "asset", "echo mcp-proxy 0.7.1")
    MachineScope.ensure_proxy()
    MachineScope.ensure_proxy()
    assert (tmp_path / "log").read_text() == "install punt-labs/tap/mcp-proxy\n"
    assert not proxy.exists()


@pytest.mark.parametrize("status", [0, 1])
def test_failed_brew_stops(proxy: Path, tmp_path: Path, status: int) -> None:
    _command(tmp_path / "brew", f"exit {status}")
    _command(tmp_path / "curl", 'echo invoked > "$HOME/log"')
    with pytest.raises(typer.Exit):
        MachineScope.ensure_proxy()
    assert not (tmp_path / "log").exists()
    assert not proxy.exists()


@pytest.fixture
def release(proxy: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    _command(
        tmp_path / "curl",
        'echo "$*" >> "$HOME/log"\n'
        'while [ "$#" -gt 0 ]; do\n'
        '  if [ "$1" = --output ]; then /bin/cp "$HOME/asset" "$2"; exit $?; fi\n'
        "  shift\ndone\nexit 1",
    )
    (tmp_path / "asset").write_bytes(_BINARY)
    monkeypatch.setitem(
        proxy_install._LINUX_SHA256, "amd64", sha256(_BINARY).hexdigest()
    )
    return proxy


def test_verified_release(release: Path, tmp_path: Path) -> None:
    original = os.environ["PATH"]
    MachineScope.ensure_proxy()
    MachineScope.ensure_proxy()
    assert os.environ["PATH"] == original
    assert release.read_bytes() == _BINARY
    log = (tmp_path / "log").read_text().splitlines()
    assert len(log) == 1
    assert "releases/download/v0.7.0/mcp-proxy-linux-amd64" in log[0]


@pytest.mark.parametrize(("machine", "arch"), [("x86_64", "amd64"), ("arm64", "arm64")])
def test_darwin_release(
    release: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    machine: str,
    arch: str,
) -> None:
    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    monkeypatch.setattr(platform, "machine", lambda: machine)
    assert MachineScope.proxy_check(Host("claude")) == ""
    monkeypatch.setitem(proxy_install._DARWIN_SHA256, arch, sha256(_BINARY).hexdigest())
    MachineScope.ensure_proxy()
    assert release.read_bytes() == _BINARY
    assert f"mcp-proxy-darwin-{arch}" in (tmp_path / "log").read_text()


@pytest.mark.parametrize("failure", ["offline", "malformed", "tampered", "version"])
def test_download_failure(
    release: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    asset = tmp_path / "asset"
    if failure == "offline":
        _command(tmp_path / "curl", "exit 7")
    elif failure == "tampered":
        asset.write_bytes(b'#!/bin/sh\necho bad > "$HOME/ran"\n' + _BINARY)
    else:
        asset.write_bytes(b"invalid" if failure == "malformed" else _BINARY + b"echo x")
        digest = sha256(asset.read_bytes()).hexdigest()
        monkeypatch.setitem(proxy_install._LINUX_SHA256, "amd64", digest)
    with pytest.raises(typer.Exit):
        MachineScope.ensure_proxy()
    assert not (tmp_path / "ran").exists()
    assert not list(release.parent.glob("*"))


def test_keep_conflicting_target(release: Path) -> None:
    release.parent.mkdir(parents=True)
    release.symlink_to("missing")
    with pytest.raises(typer.Exit):
        MachineScope.ensure_proxy()
    assert release.is_symlink()


def test_failed_check_after_publication_keeps_the_binary(
    release: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binary = (
        b'#!/bin/sh\n[ "$0" = "$HOME/.local/bin/mcp-proxy" ] && exit 1\n'
        b"echo mcp-proxy 0.7.0\n"
    )
    (tmp_path / "asset").write_bytes(binary)
    monkeypatch.setitem(
        proxy_install._LINUX_SHA256, "amd64", sha256(binary).hexdigest()
    )
    with pytest.raises(typer.Exit):
        MachineScope.ensure_proxy()
    assert release.read_bytes() == binary


def test_concurrent_install_wins(
    release: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binary = _BINARY + b'echo independent > "$HOME/.local/bin/mcp-proxy"\n'
    (tmp_path / "asset").write_bytes(binary)
    monkeypatch.setitem(
        proxy_install._LINUX_SHA256, "amd64", sha256(binary).hexdigest()
    )
    with pytest.raises(typer.Exit):
        MachineScope.ensure_proxy()
    assert release.read_text() == "independent\n"


def test_missing_bin_path(
    release: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(typer.Exit):
        MachineScope.ensure_proxy()
    assert not release.exists()
    assert not (tmp_path / "log").exists()


@pytest.fixture
def old(release: Path) -> Path:
    release.parent.parent.mkdir(mode=0o700)
    release.parent.mkdir(mode=0o700)
    _command(release, "echo mcp-proxy 0.6.0")
    return release


def test_missing_then_current(release: Path) -> None:
    assert ProxyUpgrade.prepare(dry_run=False) == ""
    assert not release.parent.exists()
    MachineScope.ensure_proxy()
    assert ProxyUpgrade.prepare(dry_run=False) == ""


def test_preview(old: Path, tmp_path: Path) -> None:
    before = old.stat()
    assert "would upgrade" in ProxyUpgrade.prepare(dry_run=True)
    assert old.stat().st_ctime_ns == before.st_ctime_ns
    assert not (tmp_path / "log").exists()


def test_upgrade_local_even_with_brew(old: Path, tmp_path: Path) -> None:
    _command(tmp_path / "brew", "exit 1")
    assert ProxyUpgrade.prepare(dry_run=False) == ""
    assert old.read_bytes() == _BINARY
    assert old.stat().st_mode & 0o777 == 0o700
    assert MachineScope.proxy_check(Host("claude")) == ""


@pytest.mark.parametrize("failure", ["digest", "probe"])
def test_upgrade_refused_before_publication_changes_nothing(
    old: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    profile = tmp_path / ".punt-labs/mcp-proxy/biff.toml"
    profile.parent.mkdir(parents=True)
    profile.write_text("user settings")
    before = old.stat()
    binary = b"#!/bin/sh\necho mcp-proxy 0.6.0\n"
    (tmp_path / "asset").write_bytes(binary)
    if failure != "digest":
        monkeypatch.setitem(
            proxy_install._LINUX_SHA256, "amd64", sha256(binary).hexdigest()
        )
    with pytest.raises(RuntimeError, match="cannot upgrade mcp-proxy"):
        ProxyUpgrade.prepare(dry_run=False)
    assert (tmp_path / "log").exists()
    assert old.stat().st_ino == before.st_ino
    assert "0.6.0" in old.read_text()
    assert list(old.parent.iterdir()) == [old]
    assert profile.read_text() == "user settings"


def test_upgrade_failing_its_path_check_keeps_the_new_binary(
    old: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = old.stat()
    binary = _BINARY + b'[ "$0" != "$HOME/.local/bin/mcp-proxy" ]\n'
    (tmp_path / "asset").write_bytes(binary)
    monkeypatch.setitem(
        proxy_install._LINUX_SHA256, "amd64", sha256(binary).hexdigest()
    )
    with pytest.raises(RuntimeError, match="cannot upgrade mcp-proxy"):
        ProxyUpgrade.prepare(dry_run=False)
    assert old.stat().st_ino != before.st_ino
    assert old.read_bytes() == binary
    assert list(old.parent.iterdir()) == [old]


@pytest.mark.parametrize(
    "kind", ["foreign", "symlink", "unrecognized", "writable", "hardlink"]
)
def test_keep_unsafe_proxy(old: Path, tmp_path: Path, kind: str) -> None:
    other = tmp_path / "original"
    if kind == "foreign":
        old.rename(tmp_path / "mcp-proxy")
    elif kind == "symlink":
        old.rename(other)
        old.symlink_to(other)
    elif kind == "unrecognized":
        _command(old, "echo another-proxy 0.1.0")
    elif kind == "writable":
        old.chmod(0o777)
    else:
        other.hardlink_to(old)
    assert ProxyUpgrade.prepare(dry_run=False)
    assert not (tmp_path / "log").exists()
    assert old.is_symlink() == (kind == "symlink")


def when_announced(monkeypatch: pytest.MonkeyPatch, change: Callable[[], None]) -> None:
    """Change the proxy between the first check and its replacement."""

    def echo(_message: str) -> None:
        change()

    monkeypatch.setattr("biff.cli.proxy_upgrade.typer.echo", echo)


def test_target_changed_before_upgrade(
    old: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def replace() -> None:
        old.unlink()
        _command(old, "echo another-proxy 0.1.0")

    when_announced(monkeypatch, replace)
    with pytest.raises(RuntimeError, match="changed during upgrade"):
        ProxyUpgrade.prepare(dry_run=False)
    assert "another-proxy" in old.read_text()


def test_directory_changed_before_upgrade(
    old: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def make_unsafe() -> None:
        old.parent.chmod(0o777)

    when_announced(monkeypatch, make_unsafe)
    with pytest.raises(RuntimeError, match="cannot upgrade mcp-proxy"):
        ProxyUpgrade.prepare(dry_run=False)
    assert "0.6.0" in old.read_text()
    assert not (tmp_path / "log").exists()


@pytest.mark.parametrize("outcome", ["success", "stale", "failed", "foreign"])
def test_upgrade_brew(
    proxy: Path, tmp_path: Path, outcome: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "bin"
    folder.mkdir()
    monkeypatch.setenv("PATH", str(folder))
    keg = tmp_path / "Cellar/mcp-proxy/0.6.0"
    binary = keg / "bin/mcp-proxy"
    binary.parent.mkdir(parents=True)
    _command(binary, "echo mcp-proxy 0.6.0")
    tap = "foreign/tap" if outcome == "foreign" else "punt-labs/tap"
    (keg / "INSTALL_RECEIPT.json").write_text('{"source":{"tap":"' + tap + '"}}')
    (folder / "mcp-proxy").symlink_to(binary)
    action = {"success": f'/bin/cp "$HOME/asset" "{binary}"', "failed": "exit 1"}
    _command(tmp_path / "asset", "echo mcp-proxy 0.7.2")
    _command(
        folder / "brew", 'echo "$*" > "$HOME/log"\n' + action.get(outcome, "exit 0")
    )
    if outcome == "foreign":
        assert ProxyUpgrade.prepare(dry_run=False)
        assert not (tmp_path / "log").exists()
        return
    assert "brew" in ProxyUpgrade.prepare(dry_run=True)
    assert not (tmp_path / "log").exists()
    if outcome == "success":
        assert ProxyUpgrade.prepare(dry_run=False) == ""
    else:
        with pytest.raises(RuntimeError, match="cannot upgrade mcp-proxy"):
            ProxyUpgrade.prepare(dry_run=False)
    assert (tmp_path / "log").read_text() == "upgrade punt-labs/tap/mcp-proxy\n"
    assert (folder / "mcp-proxy").is_symlink()
    assert not proxy.exists()
