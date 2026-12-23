"""Restart the installed CLI after a proxy kills its installer."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from biff.__main__ import app
from biff.cli.admin import AdminCommands
from biff.cli.install_recovery import InstallRecovery
from biff.wire.process_run import ProcessRun
from tests.test_harness_install import stub_current_claude

HEADER = b"# Managed by biff proxy-profile\n"
OLD = HEADER + b"# previous installation\n"
BACKUP = HEADER + b"# backup\n"
NEW = HEADER + b"# candidate\n"
JOURNAL = Path(".punt-labs/biff/install-recovery.json")
PROFILE = Path(".punt-labs/mcp-proxy/biff.toml")
SAVED = Path(".punt-labs/biff/excluded-plugins")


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
    profile = tmp_path / PROFILE
    backup = profile.with_suffix(".previous")
    if present:
        profile.parent.parent.mkdir(mode=0o700)
        profile.parent.mkdir(mode=0o700)
        profile.write_bytes(OLD)
        backup.write_bytes(BACKUP)
    crash(tmp_path)
    installed = profile.read_bytes()
    assert installed != OLD
    journal = tmp_path / JOURNAL
    assert journal.stat().st_mode & 0o777 == 0o600
    record = InstallRecovery.model_validate_json(journal.read_bytes())
    assert record.profile and record.profile.expected
    assert record.profile.expected.content == installed
    assert record.backup
    if present:
        assert record.profile.prior and record.profile.prior.content == OLD
        assert record.backup.prior and record.backup.prior.content == BACKUP
        assert record.backup.expected and record.backup.expected.content == OLD
    else:
        assert record.profile.prior is record.backup.prior is None
    assert install(tmp_path, "--recover", "--dry-run").returncode == 2
    assert install(tmp_path, "--plugins", "none", "--dry-run").returncode == 0
    assert profile.read_bytes() == installed
    result = install(tmp_path, "--recover")
    assert result.returncode == 0, result
    assert not journal.exists()
    if present:
        assert profile.read_bytes() == OLD
        assert backup.read_bytes() == BACKUP
    else:
        assert not profile.exists()
        assert not backup.exists()
    before = {p: p.stat().st_ctime_ns for p in profile.parent.iterdir()}
    assert install(tmp_path, "--recover").returncode == 0
    assert before == {p: p.stat().st_ctime_ns for p in profile.parent.iterdir()}


@pytest.mark.subprocess
def test_conflict_and_next_apply(tmp_path: Path) -> None:
    crash(tmp_path)
    profile = tmp_path / PROFILE
    expected = profile.read_bytes()
    journal = tmp_path / JOURNAL
    evidence = journal.read_bytes()
    profile.write_bytes(b"private local edit")
    for args in (("--recover",), ("--plugins", "none")):
        result = install(tmp_path, *args)
        assert result.returncode == 1
        assert str(profile) in result.stderr and str(journal) in result.stderr
        assert "biff install --recover" in result.stderr
        assert "private local edit" not in result.stderr
        assert profile.read_bytes() == b"private local edit"
        assert journal.read_bytes() == evidence
    profile.write_bytes(expected)
    result = install(tmp_path, "--plugins", "none")
    assert result.returncode == 0, result.stderr
    assert not profile.exists()
    assert not journal.exists()


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path))
    InstallRecovery.provision()
    profile = tmp_path / PROFILE
    profile.parent.mkdir(mode=0o700)
    profile.write_bytes(OLD)
    profile.with_suffix(".previous").write_bytes(BACKUP)
    (tmp_path / SAVED).write_bytes(b"pi")
    return tmp_path


@pytest.mark.subprocess
def test_crash_between_devin_link_and_cleanup(home: Path) -> None:
    code = """
import os, signal
from biff.cli.install_recovery import InstallRecovery
link = os.link
def stop(*args, **kwargs):
    link(*args, **kwargs)
    os.kill(os.getpid(), signal.SIGKILL)
os.link = stop
InstallRecovery.prepare(None, None, devin=True).publish_profile()
"""
    result = ProcessRun((sys.executable, "-c", code), timeout=30).capture_text()
    assert result.returncode == -signal.SIGKILL, result.stderr
    path = (home / PROFILE).with_name("devin.toml")
    assert path.stat().st_nlink == 2
    recovered = install(home, "--recover")
    assert recovered.returncode == 0, recovered.stderr
    assert not path.exists()
    assert not (home / JOURNAL).exists()
    assert sorted(p.name for p in path.parent.iterdir()) == [
        "biff.previous",
        "biff.toml",
    ]


def test_recovery_never_deletes_a_foreign_stage(home: Path) -> None:
    record = InstallRecovery.prepare(None, None, devin=True)
    staged = (home / PROFILE).with_name("tmp12345678")
    staged.write_bytes(b"another tool")
    staged.chmod(0o600)
    info = staged.stat()
    journal = home / JOURNAL
    forged = record.model_dump(mode="json")
    forged["devin_identity"] = {
        "name": staged.name,
        "device": info.st_dev,
        "inode": info.st_ino,
    }
    journal.write_text(json.dumps(forged, separators=(",", ":")))
    with pytest.raises(RuntimeError, match="conflict"):
        InstallRecovery.recover()
    assert staged.read_bytes() == b"another tool"


@pytest.mark.parametrize("when", ["before", "after"])
def test_rollback_preserves_concurrent_devin_profile(home: Path, when: str) -> None:
    record = InstallRecovery.prepare(NEW, None, devin=True)
    profile = (home / PROFILE).with_name("devin.toml")
    if when == "after":
        record.publish_profile()
    other = profile.with_suffix(".standalone")
    other.write_bytes(InstallRecovery.check_devin(required=False))
    other.chmod(0o600)
    identity = other.stat()
    other.replace(profile)
    if when == "before":
        with pytest.raises(OSError):
            record.publish_profile()
    assert InstallRecovery.recover()
    assert os.path.samestat(identity, profile.stat())
    assert (home / PROFILE).read_bytes() == OLD
    assert not (home / JOURNAL).exists()


@pytest.mark.parametrize("devin", [False, True])
def test_recover_mid_commit_and_repeat(home: Path, *, devin: bool) -> None:
    record = InstallRecovery.prepare(NEW, b"claude", devin=devin)
    record = record.publish_profile()
    record.publish_backup()
    extra = (home / PROFILE).with_name("devin.toml")
    assert extra.exists() is devin
    saved = home / SAVED
    saved.write_bytes(b"claude")
    saved.chmod(0o600)
    assert InstallRecovery.recover()
    assert not extra.exists()
    assert (home / PROFILE).read_bytes() == OLD
    assert (home / PROFILE).with_suffix(".previous").read_bytes() == BACKUP
    assert saved.read_bytes() == b"pi"
    assert not InstallRecovery.recover()


def test_commit_then_unchanged_install(home: Path) -> None:
    profile = home / PROFILE
    paths = (profile, profile.with_suffix(".previous"), home / SAVED)
    for attempt in range(2):
        before = [p.stat().st_ctime_ns for p in paths]
        record = InstallRecovery.prepare(NEW, b"claude")
        assert (home / JOURNAL).exists() is (attempt == 0)
        record.publish_profile()
        record.publish_backup()
        record.commit()
        assert not (home / JOURNAL).exists()
        if attempt:
            assert before == [p.stat().st_ctime_ns for p in paths]
    assert [p.read_bytes() for p in paths] == [NEW, OLD, b"claude"]


def executable(name: str) -> str:
    return f"/usr/bin/{name}"


def test_repeat_cli_install(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("shutil.which", executable)
    stub_current_claude(monkeypatch)
    paths = (home / PROFILE, (home / PROFILE).with_suffix(".previous"), home / SAVED)
    for attempt in range(2):
        before = [p.stat().st_ctime_ns for p in paths]
        result = CliRunner().invoke(app, ["install", "--plugins", "claude"])
        assert result.exit_code == 0, result.output
        assert not (home / JOURNAL).exists()
        if attempt:
            assert before == [p.stat().st_ctime_ns for p in paths]


def test_failed_diagnosis_after_rotation(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def reject(_user: str | None, *, claude: bool) -> None:
        assert claude
        assert (home / PROFILE).with_suffix(".previous").read_bytes() == OLD
        assert (home / JOURNAL).is_file()
        raise RuntimeError("diagnostic failure")

    monkeypatch.setattr("shutil.which", executable)
    stub_current_claude(monkeypatch)
    monkeypatch.setattr(AdminCommands, "diagnose", reject)
    result = CliRunner().invoke(app, ["install", "--plugins", "claude"])
    assert result.exit_code == 1 and "diagnostic failure" in result.output
    assert (home / PROFILE).read_bytes() == OLD
    assert (home / PROFILE).with_suffix(".previous").read_bytes() == BACKUP
    assert not (home / JOURNAL).exists()


def test_corrupt_journal_is_preserved(home: Path) -> None:
    InstallRecovery.prepare(NEW, None).publish_profile()
    (home / JOURNAL).write_bytes(b"invalid private record")
    result = CliRunner().invoke(app, ["install", "--recover"])
    assert result.exit_code == 1
    assert "invalid private record" not in result.output
    assert (home / JOURNAL).read_bytes() == b"invalid private record"
    assert (home / PROFILE).read_bytes() == NEW


@pytest.mark.parametrize(
    ("edit", "republish"), [(False, True), (True, True), (False, False)]
)
def test_journal_unlink_sync_failure(
    home: Path, monkeypatch: pytest.MonkeyPatch, *, edit: bool, republish: bool
) -> None:
    journal = home / JOURNAL
    profile = home / PROFILE
    saved = home / SAVED
    backup = profile.with_suffix(".previous")
    sync = os.fsync
    failed = False
    retry_failed = False

    def fail_after_unlink(fd: int) -> None:
        nonlocal failed, retry_failed
        if failed and not republish and not retry_failed:
            retry_failed = True
            raise OSError("journal republish failed")
        if (
            not failed
            and os.path.samestat(os.fstat(fd), journal.parent.stat())
            and not journal.exists()
            and saved.read_bytes() != b"pi"
        ):
            failed = True
            if edit:
                profile.write_bytes(b"external change")
            raise OSError("journal directory sync failed")
        sync(fd)

    with monkeypatch.context() as patch:
        patch.setattr("shutil.which", executable)
        stub_current_claude(patch)
        patch.setattr(os, "fsync", fail_after_unlink)
        result = CliRunner().invoke(app, ["install", "--plugins", "claude"])
    assert failed and result.exit_code == 1, result.output
    if edit:
        assert profile.read_bytes() == b"external change"
        assert journal.exists()
        assert "biff install --recover" in result.output
        record = InstallRecovery.model_validate_json(journal.read_bytes())
        assert record.profile and record.profile.expected
        profile.write_bytes(record.profile.expected.content)
        assert install(home, "--recover").returncode == 0
    elif republish:
        assert "journal directory sync failed" in result.output
    else:
        assert retry_failed
    assert profile.read_bytes() == OLD
    assert backup.read_bytes() == BACKUP
    assert saved.read_bytes() == b"pi"
    assert not journal.exists()


@pytest.mark.parametrize("phase", ["validate", "commit"])
def test_changed_profile_stops_further_writes(home: Path, phase: str) -> None:
    record = InstallRecovery.prepare(NEW, b"claude")
    record.publish_profile()
    if phase == "commit":
        record.publish_backup()
    (home / PROFILE).write_bytes(b"edited")
    with pytest.raises(OSError, match="changed file"):
        if phase == "validate":
            record.publish_backup()
        else:
            record.commit()
    assert (home / SAVED).read_bytes() == b"pi"
    assert (home / JOURNAL).exists()


def test_no_pending_recovery_does_not_create_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "absent"
    monkeypatch.setenv("HOME", str(home))
    result = CliRunner().invoke(app, ["install", "--recover"])
    assert result.exit_code == 0, result.output
    assert not home.exists()


@pytest.mark.parametrize(
    "path", [PROFILE, PROFILE.with_suffix(".previous"), JOURNAL, SAVED]
)
def test_symlink_conflict_retains_evidence(home: Path, path: Path) -> None:
    record = InstallRecovery.prepare(NEW, b"claude")
    record.publish_profile()
    target = home / path
    other = target.rename(home / "outside")
    before = other.read_bytes()
    target.symlink_to(other)
    with pytest.raises(RuntimeError, match="biff install --recover"):
        InstallRecovery.recover()
    assert target.is_symlink() and other.read_bytes() == before
    assert (home / JOURNAL).exists()
    assert (home / PROFILE).read_bytes() == NEW


def test_writer_exclusion(home: Path) -> None:
    InstallRecovery.prepare(NEW, None).publish_profile()
    with InstallRecovery.locked():
        for args in (
            ["install", "--recover"],
            ["proxy-profile", "remove"],
            ["uninstall"],
        ):
            result = CliRunner().invoke(app, args)
            assert result.exit_code == 1
            assert "another Biff" in result.output
    assert (home / PROFILE).read_bytes() == NEW
    assert InstallRecovery.recover()


@pytest.mark.parametrize("edit", [False, True])
def test_proxy_rejection(home: Path, *, edit: bool) -> None:
    claude = home / "claude"
    claude.write_text(
        '#!/bin/sh\ncase "$1" in\n--version) echo "2.1.353 (Claude Code)";;\n'
        'plugin) echo "[]";;\nesac\n'
    )
    claude.chmod(0o700)
    proxy = home / "mcp-proxy"
    mutation = 'echo edited > "$HOME/.punt-labs/mcp-proxy/biff.toml"\n' if edit else ""
    proxy.write_text(
        '#!/bin/sh\nif [ "$1" = --version ]; then echo mcp-proxy 0.7.0; exit; fi\n'
        f"{mutation}exit 1\n"
    )
    proxy.chmod(0o700)
    result = CliRunner().invoke(app, ["install", "--plugins", "claude"])
    assert result.exit_code == 1, result.output
    assert (home / PROFILE).read_bytes() == (b"edited\n" if edit else OLD)
    assert (home / PROFILE).with_suffix(".previous").read_bytes() == BACKUP
    assert (home / JOURNAL).exists() is edit
