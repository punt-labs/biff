"""Exercise the release asset without using the network or a real profile."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from zipfile import ZipFile

import pytest

from biff.cli.harness_install import HarnessInstall
from biff.cli.native_package import NativePackage
from biff.wire.process_run import ProcessRun


def archive(root: Path, version: str) -> Path:
    path = root / f"biff-opencode-{version}.zip"
    exports = {".": "./index.ts", "./tui": "./tui.ts", "./rpc": "./rpc.ts"}
    with ZipFile(path, "w") as package:
        package.writestr(
            "package.json",
            json.dumps(
                {
                    "name": "@punt-labs/biff-opencode",
                    "version": version,
                    "exports": exports,
                }
            ),
        )
        for entry in exports.values():
            package.writestr(entry[2:], "export default {}")
    return path


@pytest.fixture
def profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.delenv("OPENCODE_CONFIG_DIR", raising=False)
    folder = tmp_path / ".config/opencode"
    folder.mkdir(parents=True)
    (folder / "opencode.jsonc").write_text('{ // keep\n "plugins": ["other"]\n}')
    link = folder / "plugins/punt-biff"

    def run(process: ProcessRun) -> str:
        if process._argv[0] == "curl":
            assert "--retry" in process._argv
            assert "--connect-timeout" in process._argv
            assert process._timeout is not None and 120 < process._timeout <= 360
            name = process._argv[-1].split("/")[-1]
            shutil.copyfile(tmp_path / name, process._argv[-2])
            return ""
        if process._argv[1] == "debug":
            return "[]"
        assert process._argv[1:3] == ("plugin", "list")
        return f"biff  local  {link}" if link.exists() else ""

    monkeypatch.setattr(ProcessRun, "require_text", run)
    monkeypatch.setattr(NativePackage, "PIN", tmp_path / "opencode.json")
    return link


def candidate(root: Path, version: str) -> HarnessInstall:
    path = archive(root, version)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    tree = hashlib.sha256()
    with ZipFile(path) as package:
        for name in sorted(package.namelist()):
            data = hashlib.sha256(package.read(name)).digest()
            tree.update(name.encode() + b"\0" + data)
    pin = {"version": version, "sha256": digest, "tree": tree.hexdigest()}
    (root / "opencode.json").write_text(json.dumps(pin))
    return HarnessInstall(("opencode",), version=version, claude_version=version)


def test_activate_repeat_upgrade_rollback_remove(profile: Path, tmp_path: Path) -> None:
    first = candidate(tmp_path, "1.2.3")
    first.install()
    first.verify()
    old = profile.readlink()
    first.install()
    assert profile.readlink() == old
    second = candidate(tmp_path, "1.2.4")
    second.install()
    second.verify()
    assert profile.readlink() != old
    second.rollback()
    assert profile.readlink() == old
    first.remove()
    assert not profile.is_symlink()
    assert "// keep" in (profile.parents[1] / "opencode.jsonc").read_text()


def test_bad_digest_keeps_working_version(profile: Path, tmp_path: Path) -> None:
    first = candidate(tmp_path, "1.2.3")
    first.install()
    old = profile.readlink()
    second = candidate(tmp_path, "1.2.4")
    (tmp_path / "biff-opencode-1.2.4.zip").write_bytes(b"damaged")
    with pytest.raises(RuntimeError, match="SHA256"):
        second.install()
    assert profile.readlink() == old


def test_foreign_plugin_is_preserved(profile: Path, tmp_path: Path) -> None:
    profile.parent.mkdir()
    profile.write_text("user plugin")
    with pytest.raises(RuntimeError, match="preserve"):
        candidate(tmp_path, "1.2.3").install()
    assert profile.read_text() == "user plugin"


def test_modified_cache_cannot_be_reactivated(profile: Path, tmp_path: Path) -> None:
    first = candidate(tmp_path, "1.2.3")
    first.install()
    cached = profile.readlink()
    first.remove()
    (cached / "index.ts").write_text("unexpected change")
    with pytest.raises(RuntimeError, match="integrity"):
        first.install()
    assert not profile.is_symlink()


def test_verify_modified_active_package(profile: Path, tmp_path: Path) -> None:
    first = candidate(tmp_path, "1.2.3")
    first.install()
    (profile / "index.ts").write_text("altered")
    with pytest.raises(RuntimeError, match="integrity"):
        first.verify()
    with pytest.raises(RuntimeError, match="integrity"):
        first.install()


def test_custom_plugin_directory(
    profile: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "custom"
    monkeypatch.setenv("OPENCODE_CONFIG_DIR", str(folder))
    candidate(tmp_path, "1.2.3")
    asset = NativePackage.release("1.2.3")
    assert asset and asset.link == folder / "plugins/punt-biff"
    assert not profile.exists()


def test_foreign_symlink_parent_is_preserved(profile: Path, tmp_path: Path) -> None:
    other = tmp_path / "other"
    other.mkdir()
    profile.parent.symlink_to(other)
    with pytest.raises(RuntimeError, match="unsafe"):
        candidate(tmp_path, "1.2.3").install()
    assert not list(other.iterdir())
