"""Exercise the release asset without using the network or a real profile."""

from __future__ import annotations

import hashlib
import json
import os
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


def links(legacy: Path) -> list[Path]:
    return sorted(legacy.parent.glob("punt-biff*"))


def active(legacy: Path) -> Path:
    """Return the release folder behind the only link."""
    (link,) = links(legacy)
    return link.readlink()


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
        return "\n".join(f"biff  local  {found}" for found in links(link))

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
    first = candidate(tmp_path, "2.0.3")
    first.install()
    first.verify()
    old = active(profile)
    first.install()
    assert active(profile) == old
    second = candidate(tmp_path, "2.0.4")
    second.install()
    second.verify()
    assert active(profile) != old
    second.rollback()
    assert active(profile) == old
    first.remove()
    assert not links(profile)
    assert "// keep" in (profile.parents[1] / "opencode.jsonc").read_text()


def test_upgrade_uses_a_new_link_name(profile: Path, tmp_path: Path) -> None:
    """A running OpenCode drops a plugin whose link changes its target."""
    candidate(tmp_path, "2.0.3").install()
    (old,) = links(profile)
    second = candidate(tmp_path, "2.0.4")
    second.install()
    (new,) = links(profile)
    assert new.name != old.name
    assert new.readlink().name.startswith("github-2.0.4-")
    second.rollback()
    (restored,) = links(profile)
    assert restored == old


def test_failed_upgrade_restores_the_legacy_link(profile: Path, tmp_path: Path) -> None:
    """Biff 1.32.0 and earlier find only the fixed name."""
    candidate(tmp_path, "1.32.0").install()
    assert links(profile) == [profile]
    old = profile.readlink()
    second = candidate(tmp_path, "2.0.4")
    second.install()
    second.verify()
    assert profile not in links(profile)
    second.rollback()
    assert links(profile) == [profile]
    assert profile.readlink() == old
    second.install()
    second.remove()
    assert not links(profile)


def test_downgrade_leftover_does_not_block(profile: Path, tmp_path: Path) -> None:
    """An older installer adds its fixed link beside the newer one."""
    candidate(tmp_path, "1.32.0").install()
    receipt = tmp_path / ".punt-labs/biff/plugins/opencode.json"
    recorded = receipt.read_text()
    old = profile.readlink()
    second = candidate(tmp_path, "2.0.4")
    second.install()
    profile.symlink_to(old)
    receipt.write_text(recorded)
    third = candidate(tmp_path, "2.0.5")
    third.install()
    third.verify()
    (link,) = links(profile)
    assert link.readlink().name.startswith("github-2.0.5-")


def test_failed_link_keeps_the_old_one(
    profile: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    candidate(tmp_path, "2.0.3").install()
    old = active(profile)
    candidate(tmp_path, "2.0.4").install()
    asset = NativePackage.release("2.0.4")
    assert asset
    current = links(profile)

    def refuse(path: Path, target: Path) -> None:
        raise OSError(f"cannot link {path} to {target}")

    monkeypatch.setattr(Path, "symlink_to", refuse)
    with pytest.raises(OSError, match="cannot link"):
        asset.activate(str(old))
    assert links(profile) == current


@pytest.mark.parametrize("version", ["1.32.0", "2.0.9"])
def test_interrupted_upgrade_can_be_repeated(
    profile: Path, tmp_path: Path, version: str
) -> None:
    """Stop after the new link appears but before the old one is removed."""
    candidate(tmp_path, version).install()
    receipt = tmp_path / ".punt-labs/biff/plugins/opencode.json"
    recorded = receipt.read_text()
    (old,) = links(profile)
    target = old.readlink()
    second = candidate(tmp_path, "2.0.10")
    second.install()
    (new,) = links(profile)
    installed = new.readlink()
    new.unlink()
    old.symlink_to(target)
    new.symlink_to(installed)
    # Link times can tie or run backwards, so only the receipt is reliable.
    os.utime(new, (0, 0), follow_symlinks=False)
    receipt.write_text(recorded)
    second.install()
    second.verify(managed=True)
    assert links(profile) == [new]


def test_interrupted_upgrade_can_be_removed(profile: Path, tmp_path: Path) -> None:
    """The release that the receipt names removes both links."""
    first = candidate(tmp_path, "2.0.3")
    first.install()
    (old,) = links(profile)
    target = old.readlink()
    receipt = tmp_path / ".punt-labs/biff/plugins/opencode.json"
    recorded = receipt.read_text()
    candidate(tmp_path, "2.0.4").install()
    old.symlink_to(target)
    os.utime(links(profile)[1], (0, 0), follow_symlinks=False)
    receipt.write_text(recorded)
    first.remove()
    assert not links(profile)


def test_similar_user_link_is_preserved(profile: Path, tmp_path: Path) -> None:
    mine = profile.with_name("punt-biff-dev")
    mine.parent.mkdir()
    mine.symlink_to(tmp_path)
    asset = candidate(tmp_path, "2.0.3")
    asset.install()
    asset.remove()
    assert links(profile) == [mine]


def test_bad_digest_keeps_working_version(profile: Path, tmp_path: Path) -> None:
    first = candidate(tmp_path, "2.0.3")
    first.install()
    old = active(profile)
    second = candidate(tmp_path, "2.0.4")
    (tmp_path / "biff-opencode-2.0.4.zip").write_bytes(b"damaged")
    with pytest.raises(RuntimeError, match="SHA256"):
        second.install()
    assert active(profile) == old


def test_foreign_plugin_is_preserved(profile: Path, tmp_path: Path) -> None:
    profile.parent.mkdir()
    profile.write_text("user plugin")
    with pytest.raises(RuntimeError, match="preserve"):
        candidate(tmp_path, "2.0.3").install()
    assert profile.read_text() == "user plugin"


def test_modified_cache_cannot_be_reactivated(profile: Path, tmp_path: Path) -> None:
    first = candidate(tmp_path, "2.0.3")
    first.install()
    cached = active(profile)
    first.remove()
    (cached / "index.ts").write_text("unexpected change")
    with pytest.raises(RuntimeError, match="integrity"):
        first.install()
    assert not links(profile)


def test_verify_modified_active_package(profile: Path, tmp_path: Path) -> None:
    first = candidate(tmp_path, "2.0.3")
    first.install()
    (active(profile) / "index.ts").write_text("altered")
    with pytest.raises(RuntimeError, match="integrity"):
        first.verify()
    with pytest.raises(RuntimeError, match="integrity"):
        first.install()


def test_custom_plugin_directory(
    profile: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "custom"
    monkeypatch.setenv("OPENCODE_CONFIG_DIR", str(folder))
    candidate(tmp_path, "2.0.3")
    asset = NativePackage.release("2.0.3")
    assert asset and asset.plugins == folder / "plugins"
    assert not links(profile)


def test_foreign_symlink_parent_is_preserved(profile: Path, tmp_path: Path) -> None:
    other = tmp_path / "other"
    other.mkdir()
    profile.parent.symlink_to(other)
    with pytest.raises(RuntimeError, match="unsafe"):
        candidate(tmp_path, "2.0.3").install()
    assert not list(other.iterdir())
