"""Exercise machine installation with disposable host executables and homes."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from biff.__main__ import app
from biff.cli.admin import AdminCommands
from biff.cli.install import Host, PluginAdapter

VERSIONS = {
    "claude": "2.1.353 (Claude Code)",
    "devin": "devin 3000.17.20 (5f23852263c1)",
    "pi": "1.9.0",
    "opencode": "opencode v2.6.4",
}


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.delenv("BIFF_PLUGINS", raising=False)
    for name in VERSIONS:
        monkeypatch.delenv(f"BIFF_{name.upper()}_BIN", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path))
    return tmp_path


def binary(path: Path, version: str, help_text: str = "") -> None:
    path.write_text(
        f'#!/bin/sh\ncase "$1" in\n--version) echo "{version}";;\n'
        f'--help) echo "{help_text}";;\n*) echo "$*" >> "$HOME/actions";;\nesac\n'
    )
    path.chmod(0o700)


@pytest.mark.parametrize("mask", range(16))
def test_exact_selection(
    home: Path, mask: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter = PluginAdapter("install", lambda _: "", lambda _, _s: pytest.fail())
    monkeypatch.setattr(
        AdminCommands, "plugin_adapters", lambda: dict.fromkeys(VERSIONS, adapter)
    )
    names = [name for i, name in enumerate(VERSIONS) if mask & (1 << i)]
    for name, version in VERSIONS.items():
        binary(home / name, version, "pi - AI coding assistant with read, bash")
    binary(home / "mcp-proxy", "mcp-proxy 0.7.0")
    selection = ",".join(names) or "none"
    result = CliRunner().invoke(
        app, ["install", "--dry-run", "--non-interactive", "--plugins", selection]
    )
    assert result.exit_code == 0, result.output
    assert f"Selected plugins: {selection}\n" in result.output
    assert not (home / "actions").exists()
    assert not (home / ".punt-labs").exists()


@pytest.mark.parametrize("selection", ["claude,junk", "none,pi", "pi,", ""])
def test_invalid_before_writes(home: Path, selection: str) -> None:
    result = CliRunner().invoke(app, ["install", "--plugins", selection])
    assert result.exit_code == 2
    assert "Unknown plugin" in result.output
    assert not list(home.iterdir())


def test_repeated_options_never_hide_bad_names(home: Path) -> None:
    result = CliRunner().invoke(
        app, ["install", "--plugins", "junk", "--plugins", "none"]
    )
    assert result.exit_code == 2
    assert not list(home.iterdir())


def test_env_selection_and_core_doctor(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binary(home / "claude", VERSIONS["claude"])
    monkeypatch.setenv("BIFF_PLUGINS", "none")
    runner = CliRunner()
    result = runner.invoke(app, ["install"])
    assert result.exit_code == 0, result.output
    monkeypatch.delenv("BIFF_PLUGINS")
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 0, result.output
    assert "Plugin:" not in result.output


def test_cli_overrides_invalid_env(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BIFF_PLUGINS", "pi,pi")
    runner = CliRunner()
    assert runner.invoke(app, ["install"]).exit_code == 2
    assert runner.invoke(app, ["install", "--plugins", "pi,pi"]).exit_code == 2
    assert not list(home.iterdir())
    assert runner.invoke(app, ["install", "--plugins", "none"]).exit_code == 0


@pytest.mark.parametrize("mask", range(16))
def test_apply_selected_adapters(
    home: Path, monkeypatch: pytest.MonkeyPatch, mask: int
) -> None:
    names = [name for i, name in enumerate(VERSIONS) if mask & (1 << i)]
    calls: list[str] = []

    def apply(host: Host, stdin: str | None) -> None:
        assert stdin == ""
        assert host.executable == str(home / host.name)
        calls.append(host.name)

    adapter = PluginAdapter("install", lambda _: "", apply)
    monkeypatch.setattr(
        AdminCommands, "plugin_adapters", lambda: dict.fromkeys(VERSIONS, adapter)
    )
    for name, version in VERSIONS.items():
        binary(home / name, version, "pi - AI coding assistant")
    selection = ",".join(names) or "none"
    for flags in (["--plugins", selection], []):
        calls.clear()
        result = CliRunner().invoke(app, ["install", "--non-interactive", *flags])
        assert result.exit_code == 0, result.output
        assert calls == names


@pytest.mark.parametrize("reason", ["blocked", "unauthenticated", "skipped"])
def test_adapter_refusal(
    home: Path, monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    binary(home / "devin", VERSIONS["devin"])
    adapter = PluginAdapter("install", lambda _: reason, lambda _, _s: pytest.fail())
    monkeypatch.setattr(AdminCommands, "plugin_adapters", lambda: {"devin": adapter})
    result = CliRunner().invoke(app, ["install", "--plugins", "devin"])
    assert result.exit_code == 1
    assert f"devin: {reason}" in result.output
    assert not (home / ".punt-labs").exists()


def test_dry_run_reports_unmet_request(home: Path) -> None:
    result = CliRunner().invoke(app, ["install", "--plugins", "pi", "--dry-run"])
    assert result.exit_code == 1
    assert "pi: missing" in result.output
    assert not list(home.iterdir())


def test_legacy_cli_only(home: Path) -> None:
    binary(home / "claude", VERSIONS["claude"])
    result = CliRunner().invoke(app, ["install", "--no-plugin"])
    assert result.exit_code == 0
    assert "Installed (CLI-only)" in result.output
    assert not (home / "actions").exists()


def test_missing_override_cannot_fall_back(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binary(home / "claude", VERSIONS["claude"])
    monkeypatch.setenv("BIFF_CLAUDE_BIN", str(home / "absent"))
    result = CliRunner().invoke(app, ["install", "--plugins", "claude"])
    assert result.exit_code == 1
    assert "claude: missing" in result.output
    assert not (home / ".punt-labs").exists()


def test_symlinked_exclusions_are_never_followed(home: Path) -> None:
    folder = home / ".punt-labs/biff"
    folder.mkdir(parents=True)
    external = home / "external"
    external.write_text("none")
    (folder / "excluded-plugins").symlink_to(external)
    result = CliRunner().invoke(app, ["install"])
    assert result.exit_code == 1
    assert "unsafe" in result.output
    assert not (folder / "sessions").exists()


def test_no_substitution(home: Path) -> None:
    (home / ".devin").mkdir()
    binary(home / "pi", "1.9.0", "Compute digits of pi")
    binary(home / "opencode", "opencode v1.0.0")
    binary(home / "claude", VERSIONS["claude"])
    result = CliRunner().invoke(app, ["install", "--plugins", "devin,pi,opencode"])
    assert result.exit_code == 1
    assert "devin: missing" in result.output
    assert "pi: ineligible" in result.output
    assert "opencode: unsupported" in result.output
    assert not (home / ".punt-labs").exists()


def test_manual_host_stops_before_claude(home: Path) -> None:
    binary(home / "claude", VERSIONS["claude"])
    binary(home / "devin", VERSIONS["devin"])
    binary(home / "mcp-proxy", "mcp-proxy 0.7.0")
    result = CliRunner().invoke(app, ["install", "--plugins", "claude,devin"])
    assert result.exit_code == 1
    assert "devin: manual" in result.output
    assert not (home / ".punt-labs").exists()
    assert not (home / "actions").exists()


def test_override_and_saved_exclusions(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binary(home / "claude", "unrelated")
    binary(home / "custom", VERSIONS["claude"])
    binary(home / "mcp-proxy", "mcp-proxy 0.7.0")
    monkeypatch.setenv("BIFF_CLAUDE_BIN", str(home / "custom"))
    runner = CliRunner()
    assert runner.invoke(app, ["install", "--plugins", "none"]).exit_code == 0
    result = runner.invoke(app, ["install"])
    assert "Installed (CLI-only)" in result.output
    assert "claude: skipped" in result.output
    assert not (home / "actions").exists()
    result = runner.invoke(app, ["install", "--plugins", "claude", "--non-interactive"])
    assert result.exit_code == 0, result.output
    assert (
        "plugin install biff@punt-labs --scope user" in (home / "actions").read_text()
    )
    assert (home / ".punt-labs/mcp-proxy/biff.toml").exists()
    assert (
        "Selected plugins: claude"
        in runner.invoke(app, ["install", "--dry-run"]).output
    )
