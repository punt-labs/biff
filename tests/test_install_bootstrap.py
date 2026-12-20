"""Exercise the piped installer with isolated tool and home directories."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from typer.testing import CliRunner

from biff.__main__ import app
from biff.wire.process_run import ProcessRun

SCRIPT = Path(__file__).parents[1] / "install.sh"


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    tools = tmp_path / "tools"
    tools.mkdir()
    for name, body in {
        "uv": 'echo "uv $*" >> "$HOME/events"\n'
        'if [ "$*" = "tool dir --bin" ]; then echo "$HOME/tools"; fi',
        "biff": 'echo "biff $*" >> "$HOME/events"\n'
        'if [ "$*" = "install --help" ]; then echo "--plugins"; fi\n'
        'if [ "$1" = install ] && [ "$2" != --help ]; then exit "${DOCTOR_RC:-0}"; fi',
        "git": 'echo "git $*" >> "$HOME/events"; exit 1',
        "ssh": 'echo "ssh $*" >> "$HOME/events"; exit 1',
        "claude": 'echo "claude $*" >> "$HOME/events"; exit 1',
    }.items():
        path = tools / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o700)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", f"{tools}:/usr/bin:/bin")
    monkeypatch.delenv("BIFF_NO_PLUGIN", raising=False)
    monkeypatch.delenv("BIFF_PLUGINS", raising=False)
    return tmp_path


def bootstrap(*args: str) -> tuple[int, str]:
    done = ProcessRun(
        ["/bin/sh", "-s", "--", *args],
        cwd=Path.home(),
        stdin=SCRIPT.read_text(),
        env=dict(os.environ),
        timeout=10,
    ).capture_text()
    return done.returncode, done.stdout + done.stderr


@pytest.mark.parametrize("selection", ["none", "pi,devin", "claude,opencode"])
def test_dry_run_writes_nothing(home: Path, selection: str) -> None:
    (home / "tools/biff").unlink()
    status, output = bootstrap("--plugins", selection, "--dry-run")
    assert status == 0, output
    assert selection in output
    assert list(home.iterdir()) == [home / "tools"]


@pytest.mark.parametrize(
    "args",
    [
        ["--plugins"],
        ["--plugins", ""],
        ["--plugins", "pi,"],
        ["--plugins=none,claude"],
        ["--plugins", "pi,unknown"],
        ["--plugins", "devin", "--no-plugin"],
        ["--plugins", "opencode", "--plugins", "pi"],
    ],
)
def test_invalid_selection_precedes_every_write(home: Path, args: list[str]) -> None:
    assert bootstrap(*args)[0] == 2
    assert list(home.iterdir()) == [home / "tools"]


def test_validate_environment_before_install(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BIFF_PLUGINS", "invalid")
    assert bootstrap()[0] == 2
    assert list(home.iterdir()) == [home / "tools"]
    assert bootstrap("--plugins", "none")[0] == 0
    monkeypatch.setenv("BIFF_PLUGINS", "pi,devin")
    assert "pi,devin" in bootstrap("--dry-run")[1]


def test_bootstrap_forwards_explicit_devin_scope(home: Path) -> None:
    assert bootstrap("--plugins", "devin", "--devin-scope", "cloud")[0] == 0
    assert (
        "biff install --plugins devin --devin-scope cloud"
        in (home / "events").read_text()
    )


def test_preview_skips_cli_without_scope_support(home: Path) -> None:
    (home / "tools/biff").write_text(
        '#!/bin/sh\nif [ "$*" = "install --help" ]; then echo "--plugins --dry-run"; '
        'else echo unexpected >> "$HOME/events"; exit 2; fi\n'
    )
    status, output = bootstrap(
        "--plugins", "devin", "--devin-scope", "local", "--dry-run"
    )
    assert status == 0 and "Dry run: no changes" in output
    assert not (home / "events").exists()


def test_preview_uses_installed_cli_when_available(home: Path) -> None:
    path = home / "tools/biff"
    path.write_text(
        '#!/bin/sh\ncase "$*" in\n'
        '"install --help") echo --plugins;;\n'
        '"install --plugins devin --dry-run") echo "devin: active=false";;\n'
        "*) exit 2;;\nesac\n"
    )
    status, output = bootstrap("--plugins", "devin", "--dry-run")
    assert status == 0 and "active=false" in output
    assert not (home / "events").exists()


def test_repeat_skips_matching_uv_install(home: Path) -> None:
    uv = home / "tools/uv"
    version = SCRIPT.read_text().split('VERSION="', 1)[1].split('"', 1)[0]
    uv.write_text(
        uv.read_text()
        + f'\nif [ "$*" = "tool list" ]; then echo "punt-biff v{version}"; fi\n'
    )
    assert bootstrap("--plugins", "none")[0] == 0
    assert "uv tool install" not in (home / "events").read_text()


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ([], "biff install"),
        (["--plugins=pi,opencode"], "biff install --plugins pi,opencode"),
        (["--no-plugin"], "biff install --plugins none"),
        (["--plugins", "none"], "biff install --plugins none"),
        (["--plugins", "claude"], "biff install --plugins claude"),
    ],
)
def test_forwards_once_and_verifies(home: Path, args: list[str], expected: str) -> None:
    status, output = bootstrap(*args, "--non-interactive")
    assert status == 0, output
    events = (home / "events").read_text().splitlines()
    assert events[-2:] == ["biff install --help", f"{expected} --non-interactive"]
    assert all(line.startswith(("uv ", "biff ")) for line in events)


def test_environment_and_doctor_failure(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BIFF_NO_PLUGIN", "1")
    monkeypatch.setenv("DOCTOR_RC", "7")
    status, output = bootstrap()
    assert status != 0 and "ready!" not in output
    assert "biff install --plugins none\n" in (home / "events").read_text()


def test_legacy_registration_stops_on_missing_proxy(home: Path) -> None:
    (home / "tools/biff").write_text(
        '#!/bin/sh\nif [ "$*" = "proxy-profile install" ]; then exit 1; fi\n'
    )
    status, output = bootstrap("--plugins", "claude")
    assert status == 1 and "profile registration failed" in output
    assert "claude plugin" not in (home / "events").read_text()
    assert bootstrap("--plugins", "none")[0] == 0


@pytest.mark.parametrize(("count", "expected"), [(1, 0), (2, 1)])
def test_legacy_core_only_accepts_only_the_missing_plugin(
    home: Path, count: int, expected: int
) -> None:
    (home / "tools/biff").write_text(
        '#!/bin/sh\nif [ "$1" = doctor ]; then\n'
        'echo "  ✗ Plugin: not installed (run: biff install)"\n'
        f'echo "{count} required check(s) failed."\nexit 1\nfi\n'
    )
    status, output = bootstrap("--plugins", "none")
    assert status == expected, output
    assert ("CLI is ready!" in output) == (expected == 0)


def test_doctor_without_a_claude_host(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(home)
    monkeypatch.setenv("PATH", str(home / "empty"))
    result = CliRunner().invoke(app, ["doctor"])
    assert "Plugin:" not in result.output
    assert result.exit_code == 0, result.output
