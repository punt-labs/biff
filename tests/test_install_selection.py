"""Exercise machine installation with disposable host executables and homes."""

from __future__ import annotations

from importlib.metadata import version as pkg_version
from pathlib import Path

import pytest
from typer.testing import CliRunner

from biff.__main__ import app
from biff.cli.admin import AdminCommands
from biff.wire.process_run import ProcessRun
from tests.test_harness_install import Hosts

pytestmark = pytest.mark.usefixtures("isolated_doctor")

VERSIONS = {
    "claude": "2.1.353 (Claude Code)",
    "devin": "devin 3000.17.20 (5f23852263c1)",
    "pi": "1.9.0",
    "opencode": "opencode v2.6.4",
}


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path))
    return tmp_path


def binary(path: Path, version: str, help_text: str = "") -> None:
    path.write_text(
        f'#!/bin/sh\ncase "$1" in\n--version) echo "{version}";;\n'
        f'--help) echo "{help_text}";;\n*) echo "$*" >> "$HOME/actions";;\nesac\n'
    )
    path.chmod(0o700)


@pytest.fixture
def managers(home: Path, monkeypatch: pytest.MonkeyPatch) -> Hosts:
    def verified(_plan: object) -> None:
        pass

    monkeypatch.setattr("biff.cli.bridge_policy.BridgePlan.verify", verified)
    hosts = Hosts(pkg_version("punt-biff-claude-code"))
    monkeypatch.delenv("PI_CODING_AGENT_DIR", raising=False)

    def run(self: ProcessRun) -> str:
        path = Path(self._argv[0])
        assert path.parent == home
        assert self._stdin == ""
        name = "claude" if path.name == "custom" else path.name
        return hosts.run((name, *self._argv[1:]))

    def healthy(_user: str | None, *, claude: bool) -> None:
        assert claude == ("claude" in hosts.installed)

    monkeypatch.setattr(ProcessRun, "require_text", run)
    monkeypatch.setattr(AdminCommands, "diagnose", healthy)
    return hosts


@pytest.mark.parametrize("mask", range(16))
def test_exact_selection(home: Path, mask: int, managers: Hosts) -> None:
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
    assert not managers.mutations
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
def test_apply_selected_adapters(home: Path, managers: Hosts, mask: int) -> None:
    names = [name for i, name in enumerate(VERSIONS) if mask & (1 << i)]
    binary(home / "mcp-proxy", "mcp-proxy 0.7.0")
    for name, version in VERSIONS.items():
        binary(home / name, version, "pi - AI coding assistant")
    selection = ",".join(names) or "none"
    for attempt, flags in enumerate((["--plugins", selection], [], [])):
        previous = managers.mutations.copy()
        result = CliRunner().invoke(app, ["install", "--non-interactive", *flags])
        assert result.exit_code == 0, result.output
        assert set(managers.installed) == set(names if flags else VERSIONS)
        if attempt == 2:
            assert managers.mutations == previous


@pytest.mark.parametrize("reason", ["blocked", "unauthenticated", "local"])
def test_adapter_refusal(home: Path, managers: Hosts, reason: str) -> None:
    binary(home / "devin", VERSIONS["devin"])
    if reason == "unauthenticated":
        managers.auth = "Not logged in"
    else:
        managers.installed["devin"] = (
            "biff (blocked)" if reason == "blocked" else "biff (unknown)"
        )
    result = CliRunner().invoke(app, ["install", "--plugins", "devin"])
    assert result.exit_code == 1
    assert reason in result.output
    assert not managers.mutations
    assert not (home / ".punt-labs").exists()


def test_dry_run_reports_unmet_request(home: Path) -> None:
    result = CliRunner().invoke(app, ["install", "--plugins", "pi", "--dry-run"])
    assert result.exit_code == 1
    assert "pi: missing" in result.output
    assert not list(home.iterdir())


def test_preview_explains_what_will_change(home: Path, managers: Hosts) -> None:
    binary(home / "pi", VERSIONS["pi"], "pi - AI coding assistant")
    binary(home / "devin", VERSIONS["devin"])
    managers.installed["devin"] = "biff unversioned /home/example/plugins/devin"
    preview = CliRunner().invoke(app, ["install", "--dry-run"])
    assert preview.exit_code == 0, preview.output
    assert "Preview" in preview.output
    assert "No changes made" in preview.output
    assert "preserved local checkout" in preview.output
    assert "pi: selected 1.9.0" in preview.output
    assert "\x1b[" not in preview.output
    assert not managers.mutations
    result = CliRunner().invoke(app, ["install"])
    assert result.exit_code == 0, result.output
    assert "Verified: Pi" in result.output
    assert "Verified: Devin" not in result.output


def test_selected_claude_provisions_missing_proxy(home: Path, managers: Hosts) -> None:
    binary(home / "claude", VERSIONS["claude"])
    brew = home / "brew"
    brew.write_text(
        '#!/bin/sh\n[ "$*" = "install punt-labs/tap/mcp-proxy" ] || exit 2\n'
        'printf "#!/bin/sh\\necho mcp-proxy 0.7.0\\n" > "$HOME/mcp-proxy"\n'
        '/bin/chmod 700 "$HOME/mcp-proxy"\n'
    )
    brew.chmod(0o700)
    runner = CliRunner()
    args = ["install", "--plugins", "claude"]
    assert runner.invoke(app, [*args, "--dry-run"]).exit_code == 0
    assert not (home / "mcp-proxy").exists()
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    assert (home / "mcp-proxy").is_file()
    assert "claude" in managers.installed


@pytest.mark.parametrize(
    ("offered", "explicit", "code"),
    [("1.0.1", False, 1), ("99.0.0", False, 0), ("99.0.0", True, 1)],
    ids=["still-old", "newer-than-installer", "newer-but-requested"],
)
def test_marketplace_offers_another_release(
    home: Path,
    managers: Hosts,
    monkeypatch: pytest.MonkeyPatch,
    offered: str,
    *,
    explicit: bool,
    code: int,
) -> None:
    def healthy(_user: str | None, *, claude: bool) -> None:
        pass

    binary(home / "claude", VERSIONS["claude"])
    binary(home / "pi", VERSIONS["pi"], "pi - AI coding assistant")
    binary(home / "mcp-proxy", "mcp-proxy 0.7.0")
    managers.market = True
    managers.installed["claude"] = "1.0.0"
    managers.claude_version = offered
    monkeypatch.setattr(AdminCommands, "diagnose", healthy)
    selection = ["--plugins", "claude,pi"] if explicit else []
    result = CliRunner().invoke(app, ["install", *selection])
    assert result.exit_code == code, result.output
    assert offered in result.output
    assert ("Verified: Pi" in result.output) == (code == 0)
    assert "Verified: Claude" not in result.output


@pytest.mark.parametrize("broken", ["marketplace", "pi", "proxy"])
def test_one_unusable_host_does_not_stop_the_others(
    home: Path, managers: Hosts, monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    run = managers.run

    def fail(argv: tuple[str, ...]) -> str:
        if broken == "marketplace" and argv[1:4] == ("plugin", "marketplace", "list"):
            return '[{"name": "punt-labs", "url": "/checkout"}]'
        if broken == "pi" and argv[:2] == ("pi", "list"):
            raise RuntimeError("pi: failed pi list")
        return run(argv)

    monkeypatch.setattr(managers, "run", fail)
    bad = "pi" if broken == "pi" else "claude"
    binary(home / bad, VERSIONS[bad], "pi - AI coding assistant")
    binary(home / "opencode", VERSIONS["opencode"])
    binary(home / "mcp-proxy", "mcp-proxy 0.7.0")
    if broken == "proxy":
        (home / "mcp-proxy").write_text("#!/bin/sh\nexit 3\n")
    result = CliRunner().invoke(app, ["install"])
    assert result.exit_code == 0, result.output
    assert f"{bad}: skipped (" in result.output
    assert "Verified: OpenCode" in result.output
    assert set(managers.installed) == {"opencode"}
    assert CliRunner().invoke(app, ["install", "--plugins", bad]).exit_code == 1


def test_unmanaged_old_proxy_is_blocked_in_preview(home: Path, managers: Hosts) -> None:
    binary(home / "claude", VERSIONS["claude"])
    binary(home / "mcp-proxy", "mcp-proxy 0.6.0")
    result = CliRunner().invoke(app, ["install", "--plugins", "claude", "--dry-run"])
    assert result.exit_code == 1, result.output
    assert "Selected plugins: none" in result.output
    assert "mcp-proxy" in result.output
    assert not managers.mutations


def test_devin_downgrade_is_not_verified(home: Path, managers: Hosts) -> None:
    binary(home / "devin", VERSIONS["devin"])
    binary(home / "mcp-proxy", "mcp-proxy 0.7.0")
    managers.installed["devin"] = "biff (local) v99.0.0 punt-labs/biff#plugins/devin"
    result = CliRunner().invoke(app, ["install", "--plugins", "devin"])
    assert result.exit_code == 1, result.output
    assert "downgrade" in result.output
    assert not managers.mutations


def test_legacy_cli_only(home: Path) -> None:
    binary(home / "claude", VERSIONS["claude"])
    result = CliRunner().invoke(app, ["install", "--no-plugin"])
    assert result.exit_code == 0
    assert "Installed (CLI-only)" in result.output
    assert "start it yourself" not in result.output
    assert "on demand" in result.output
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


def test_automatic_selection_skips_signed_out_host(home: Path, managers: Hosts) -> None:
    managers.auth = "Not logged in"
    binary(home / "devin", VERSIONS["devin"])
    binary(home / "pi", VERSIONS["pi"], "pi - AI coding assistant")
    result = CliRunner().invoke(app, ["install", "--non-interactive"])
    assert result.exit_code == 0, result.output
    assert "unauthenticated" in result.output
    assert "Selected plugins: pi" in result.output
    assert set(managers.installed) == {"pi"}
    assert not (home / ".punt-labs/biff/excluded-plugins").exists()


@pytest.mark.parametrize("row", ["", "  • biff v1.29.1"])
def test_devin_version_only_inventory_is_read_only(
    home: Path, managers: Hosts, row: str
) -> None:
    binary(home / "devin", "devin 3000.14.30821")
    binary(home / "pi", VERSIONS["pi"], "pi - AI coding assistant")
    binary(home / "opencode", "opencode v2.6.6")
    inventory = (
        "Installed plugins\n\n  • devin-playbooks v0.1.0\n"
        "  • linear unversioned\n  • slack-remote unversioned\n" + row
    )
    managers.installed["devin"] = inventory
    runner = CliRunner()
    for args in (["--dry-run"], [], []):
        result = runner.invoke(app, ["install", *args])
        assert result.exit_code == 0, result.output
        assert "Selected plugins: pi,opencode" in result.output
        assert "devin update" in result.output
        assert managers.installed["devin"] == inventory
    assert not any(cmd.startswith("devin ") for cmd in managers.mutations)
    assert not (home / ".punt-labs/biff/plugins/devin.json").exists()
    assert runner.invoke(app, ["install", "--plugins", "devin"]).exit_code == 1
    assert managers.installed["devin"] == inventory


def test_logged_out_host_stops_before_claude(home: Path, managers: Hosts) -> None:
    managers.auth = "Not logged in"
    binary(home / "claude", VERSIONS["claude"])
    binary(home / "devin", VERSIONS["devin"])
    binary(home / "mcp-proxy", "mcp-proxy 0.7.0")
    result = CliRunner().invoke(app, ["install", "--plugins", "claude,devin"])
    assert result.exit_code == 1
    assert "unauthenticated" in result.output
    assert not managers.mutations
    assert not (home / ".punt-labs").exists()
    assert not (home / "actions").exists()


def test_automatic_install_skips_foreign_opencode(home: Path, managers: Hosts) -> None:
    binary(home / "pi", VERSIONS["pi"], "pi - AI coding assistant")
    binary(home / "opencode", VERSIONS["opencode"])
    managers.configured = ["@punt-labs/biff-opencode@1.0.0"]
    result = CliRunner().invoke(app, ["install"])
    assert result.exit_code == 0, result.output
    assert "preserve user installation" in result.output
    assert "Verified: Pi" in result.output
    assert set(managers.installed) == {"pi"}
    assert managers.configured == ["@punt-labs/biff-opencode@1.0.0"]
    assert not (home / ".punt-labs/biff/plugins/opencode.json").exists()


def test_pi_tools_does_not_block_opencode(home: Path, managers: Hosts) -> None:
    binary(home / "pi", VERSIONS["pi"], "pi - AI coding assistant")
    binary(home / "opencode", VERSIONS["opencode"])
    managers.installed["pi"] = "npm:@punt-labs/pi-tools"
    result = CliRunner().invoke(app, ["install", "--non-interactive"])
    assert result.exit_code == 0, result.output
    assert "biff-bridge" in result.output
    assert "Verified: OpenCode" in result.output
    assert managers.installed["pi"] == "npm:@punt-labs/pi-tools"


def test_legacy_opencode_does_not_block_pi(home: Path, managers: Hosts) -> None:
    binary(home / "pi", VERSIONS["pi"], "pi - AI coding assistant")
    binary(home / "opencode", VERSIONS["opencode"])
    managers.mcp = {"biff": {"command": ["biff", "mcp", "--user", "old"]}}
    result = CliRunner().invoke(app, ["install", "--non-interactive"])
    assert result.exit_code == 0, result.output
    assert "fixed-user" in result.output
    assert "Verified: Pi" in result.output
    assert set(managers.installed) == {"pi"}
    assert "disable the old server" not in result.output
    assert CliRunner().invoke(app, ["install", "--plugins", "opencode"]).exit_code == 1


def test_override_and_prior_cli_only_install(
    home: Path, monkeypatch: pytest.MonkeyPatch, managers: Hosts
) -> None:
    binary(home / "claude", "unrelated")
    binary(home / "custom", VERSIONS["claude"])
    binary(home / "mcp-proxy", "mcp-proxy 0.7.0")
    monkeypatch.setenv("BIFF_CLAUDE_BIN", str(home / "custom"))
    runner = CliRunner()
    assert runner.invoke(app, ["install", "--plugins", "none"]).exit_code == 0
    result = runner.invoke(app, ["install"])
    assert result.exit_code == 0, result.output
    assert "Selected plugins: claude" in result.output
    assert set((home / "actions").read_text().splitlines()) == {
        "--config biff --profile-version 1 --check-config"
    }
    result = runner.invoke(app, ["install", "--plugins", "claude", "--non-interactive"])
    assert result.exit_code == 0, result.output
    assert "claude plugin install biff@punt-labs --scope user" in managers.mutations
    assert (home / ".punt-labs/mcp-proxy/biff.toml").exists()
    assert (
        "Selected plugins: claude"
        in runner.invoke(app, ["install", "--dry-run"]).output
    )
