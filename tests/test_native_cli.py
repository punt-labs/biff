"""Drive the Biff console script against disposable host package managers."""

from __future__ import annotations

import json
import os
import shutil
import sys
from importlib.metadata import version
from pathlib import Path

import pytest

from biff.wire.process_run import ProcessRun
from tests.test_install_selection import VERSIONS, binary

_MANAGER = """
import json
import os
import sys
from pathlib import Path

home = Path.home()
if (home / "check-prompts").exists():
    assert os.environ["GIT_TERMINAL_PROMPT"] == "0"
name = Path(sys.argv[0]).name.removeprefix("custom-")
args = sys.argv[1:]
if args[0] == "--version":
    print(versions[name])
    sys.exit()
if args[0] == "--help":
    print("pi - AI coding assistant")
    sys.exit()
assert sys.stdin.read() == ""
assert Path(sys.argv[0]).name.startswith("custom-")
installed = home / name
market = home / "market"
pkg = home / ".pi/agent/npm/node_modules/@punt-labs/biff-pi/package.json"
registry = home / ".claude/plugins/installed_plugins.json"
value = installed.read_text() if installed.exists() else ""
if args[:2] == ["plugin", "marketplace"]:
    if args[2] == "list":
        row = dict(name="punt-labs", url=market.read_text()) if market.exists() else {}
        if market.exists() and market.read_text() == "github":
            row = dict(name="punt-labs", source="github",
                       repo="punt-labs/claude-plugins")
        print(json.dumps([row] if row else []))
    elif args[2] == "add":
        market.write_text(args[3])
    elif args[2] == "update":
        assert args[3] == "punt-labs" and market.exists()
    else:
        market.unlink()
elif args == ["plugin", "list", "--json"]:
    row = dict(id="biff@punt-labs", enabled=True, version=value, scope="user")
    print(json.dumps([row] if value else []))
elif args == ["auth", "status"]:
    print("Not logged in" if (home / "logout").exists() else "Logged in as tester")
elif args == ["plugins", "update", "biff"]:
    installed.write_text(value.replace("1.0.0", release))
elif args == ["plugins", "install", "--help"]:
    print("--local --cloud")
elif args[0] == "api":
    assert name == "opencode" and Path.cwd() == home
    if args[1:3] == ["get", "/api/session/ses_test"]:
        print(json.dumps({"data":{"location":{"directory":str(home)}}}))
    elif args[1] == "get" and args[2].startswith("/api/mcp?"):
        print((home / "mcp.json").read_text())
    else:
        assert args[1] == "post" and args[2].startswith("/api/rpc/biff/diagnostic?")
        assert json.loads(args[4]) == {"input": {"sessionID": "ses_test"}}
        print((home / "diagnostic.json").read_text())
elif args[0] == "debug":
    print('{"secret":"PRIVATE_VALUE"}' if (home / "bad-config").exists() else "[]")
elif "list" in args:
    print(value)
elif "remove" in args or "uninstall" in args:
    if name == "devin":
        assert args == ["plugins", "remove", "biff", "--" + value.split()[1][1:-1]]
    installed.unlink()
    if name == "pi":
        pkg.unlink()
    if name == "claude":
        registry.unlink(missing_ok=True)
elif name == "claude":
    installed.write_text(release)
    if not (home / "bad-doctor").exists():
        registry.parent.mkdir(parents=True, exist_ok=True)
        row = {"plugins": {"biff@punt-labs": [{"version": release}]}}
        registry.write_text(json.dumps(row))
elif name == "devin":
    state = " inactive" if (home / "inactive").exists() else ""
    installed.write_text("biff (local) punt-labs/biff#plugins/devin" + state)
elif name == "pi":
    installed.write_text(args[1])
    pkg.parent.mkdir(parents=True, exist_ok=True)
    pkg.write_text(json.dumps({"version": release}))
else:
    installed.write_text(args[2])
    if (home / "fail").exists():
        sys.exit(1)
"""


@pytest.fixture
def native(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, private_port: int) -> Path:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    folder = tmp_path / "bin"
    folder.mkdir()
    # The console script does not inherit pytest's service-manager patch.
    # Set the port before either the service spec or run directory imports it.
    (folder / "sitecustomize.py").write_text(
        "import sys\n"
        "if sys.argv[0].endswith('/biff'):\n"
        "    from biff.wire import default_port\n"
        f"    default_port.DEFAULT_PORT = {private_port}\n"
        "    from biff.wire.supervision.host import Detection, ServiceHost\n"
        "    absent = Detection('absent', None, '')\n"
        "    ServiceHost.detect = staticmethod(lambda spec: absent)\n"
    )
    monkeypatch.setenv("PATH", str(folder))
    for name in VERSIONS:
        path = folder / f"custom-{name}"
        path.write_text(
            f"#!{sys.executable}\nversions = {VERSIONS!r}\n"
            f"release = {version('punt-biff')!r}\n" + _MANAGER
        )
        path.chmod(0o700)
        monkeypatch.setenv(f"BIFF_{name.upper()}_BIN", str(path))
    proxy = folder / "mcp-proxy"
    proxy.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "if '--hook' not in sys.argv:\n"
        "    print('mcp-proxy 0.7.0'); sys.exit()\n"
        "caller = dict(session_id=json.load(sys.stdin)['session_id'],\n"
        "              agent_id=os.environ['CLAUDE_PID'])\n"
        "update = {'updatedInput':{'_caller':caller}}\n"
        "print(json.dumps({'hookSpecificOutput':update}))\n"
    )
    proxy.chmod(0o700)
    return tmp_path


def cli(*args: str, code: int = 0) -> str:
    env = {
        key: val
        for key, val in os.environ.items()
        if key.endswith("_BIN") and key.startswith("BIFF_")
    }
    env.update(HOME=str(Path.home()), PATH=os.environ["PATH"], PUNT_TELEMETRY="off")
    env["PYTHONPATH"] = str(Path.home() / "bin")
    if (Path.home() / "diagnostic.json").exists():
        env["OPENCODE_SESSION_ID"] = "ses_test"
    biff = Path(sys.executable).with_name("biff")
    proc = ProcessRun(
        (str(biff), *args), env=env, timeout=40, stdin=""
    ).capture_merged_text()
    assert proc.returncode == code, proc.stdout
    return proc.stdout


@pytest.mark.parametrize("mask", range(16))
def test_subsets(native: Path, mask: int) -> None:
    selected = [n for i, n in enumerate(VERSIONS) if mask & (1 << i)]
    selection = ",".join(selected) or "none"
    output = cli("install", "--plugins", selection, "--non-interactive")
    assert "All required checks passed" in output
    assert "not answering" in output
    assert [n for n in VERSIONS if (native / n).exists()] == selected
    assert (native / ".punt-labs/mcp-proxy/biff.toml").exists() == (
        "claude" in selected
    )
    assert (native / ".punt-labs/mcp-proxy/devin.toml").exists() == (
        "devin" in selected
    )


def test_devin_only_preserves_claude_and_verifies_profile(native: Path) -> None:
    folder = native / ".punt-labs/mcp-proxy"
    folder.parent.mkdir(mode=0o700)
    folder.mkdir(mode=0o700)
    claude = folder / "biff.toml"
    claude.write_text("manual\n")
    plugin = Path(__file__).parents[1] / "plugins/devin/profile/devin.toml"
    devin = folder / "devin.toml"
    for _ in range(2):
        result = cli("install", "--plugins", "devin", "--non-interactive")
        assert "Verified bridges: devin" in result
        assert devin.read_bytes() == plugin.read_bytes()
        assert devin.stat().st_mode & 0o777 == 0o600
    devin.write_text("manual edit\n")
    assert "devin.toml" in cli("install", "--plugins", "devin", code=1)
    assert devin.read_text() == "manual edit\n"
    assert claude.read_text() == "manual\n"


def test_inactive_devin_is_installed_but_not_active(native: Path) -> None:
    (native / "devin").write_text("biff (local) punt-labs/biff#plugins/devin disabled")
    text = cli("install", "--plugins", "devin", "--dry-run")
    assert "present=true installable=true installed=true" in text
    assert "active=false authenticated=true" in text
    assert not (native / ".punt-labs").exists()


def test_cloud_requires_policy_before_mutation(native: Path) -> None:
    result = cli("install", "--plugins", "devin", "--devin-scope", "cloud", code=1)
    assert "blocked" in result.lower()
    assert not (native / "devin").exists()
    assert not (native / ".punt-labs").exists()


def test_noninteractive_disables_git_prompts(native: Path) -> None:
    (native / "check-prompts").touch()
    cli("install", "--plugins", "devin", "--non-interactive")


def test_current_external_devin_gets_a_bridge_without_adoption(native: Path) -> None:
    row = (
        f"biff v{version('punt-biff')} https://github.com/punt-labs/biff#plugins/devin"
    )
    registration = native / "devin"
    registration.write_text(row)
    for _ in range(2):
        output = cli("install", "--plugins", "devin", "--non-interactive")
        assert "managed by Devin" in output
        assert "Verified bridges: devin" in output
        assert (native / ".punt-labs/mcp-proxy/devin.toml").is_file()
        assert not (native / ".punt-labs/biff/plugins/devin.json").exists()
    cli("uninstall", "--plugins", "devin")
    assert registration.read_text() == row


def test_foreign_old_proxy_is_kept_and_direct_hosts_install(native: Path) -> None:
    proxy = native / "bin/mcp-proxy"
    binary(proxy, "mcp-proxy 0.6.0")
    before = proxy.read_bytes()
    output = cli("install", "--non-interactive")
    assert "Verified: Pi, OpenCode" in output
    assert "mcp-proxy" in output
    assert not (native / "claude").exists()
    assert not (native / "devin").exists()
    assert proxy.read_bytes() == before
    assert "mcp-proxy" in cli("install", "--plugins", "claude", code=1)
    assert proxy.read_bytes() == before


def test_updates_older_plugins_without_asking(native: Path) -> None:
    release = version("punt-biff")
    (native / "market").write_text("github")
    (native / "claude").write_text("1.0.0")
    (native / "devin").write_text(
        "biff v1.0.0 https://github.com/punt-labs/biff#plugins/devin"
    )
    for _ in range(2):
        output = cli("install")
        assert "[y/N]" not in output and "confirmation" not in output
        assert "Verified: Claude Code, Devin, Pi, OpenCode" in output
        assert (native / "claude").read_text() == release
        assert f"v{release}" in (native / "devin").read_text()


@pytest.mark.subprocess
@pytest.mark.skipif(sys.platform != "linux", reason="util-linux script")
def test_piped_install_in_a_terminal_asks_nothing(native: Path) -> None:
    tool = shutil.which("script", path=os.defpath)
    if not tool:
        pytest.skip("no terminal recorder")
    folder = native / "bin"
    release = version("punt-biff")
    (folder / "biff").symlink_to(Path(sys.executable).with_name("biff"))
    uv = folder / "uv"
    uv.write_text(
        '#!/bin/sh\ncase "$*" in\n'
        '"tool dir --bin") echo "$HOME/bin";;\n'
        f'"tool list --show-version-specifiers") '
        f'echo "punt-biff v{release} [required: =={release}]";;\n*) exit 3;;\nesac\n'
    )
    uv.chmod(0o700)
    (native / "market").write_text("github")
    (native / "claude").write_text("1.0.0")
    (native / "devin").write_text(
        "biff v1.0.0 https://github.com/punt-labs/biff#plugins/devin"
    )
    (native / "install.sh").write_bytes(
        (Path(__file__).parents[1] / "install.sh").read_bytes()
    )
    env = {
        k: v
        for k, v in os.environ.items()
        if k.startswith("BIFF_") and k.endswith("_BIN")
    }
    env.update(
        HOME=str(native),
        PATH=f"{folder}:{os.defpath}",
        PYTHONPATH=str(folder),
        SHELL="/bin/sh",
        NO_COLOR="1",
        PUNT_TELEMETRY="off",
    )
    for _ in range(2):
        result = ProcessRun(
            [tool, "-qefc", "cat install.sh | sh", "/dev/null"],
            cwd=native,
            env=env,
            stdin="",
            timeout=90,
        ).capture_merged_text()
        assert result.returncode == 0, result.stdout
        assert "[y/N]" not in result.stdout
        assert "Verified: Claude Code, Devin, Pi, OpenCode" in result.stdout
        assert (native / "claude").read_text() == release
        assert f"v{release}" in (native / "devin").read_text()
        assert not (native / ".punt-labs/biff/plugins/devin.json").exists()


@pytest.mark.parametrize("command", ["install", "doctor"])
def test_disabled_devin_fails_checks(native: Path, command: str) -> None:
    cli("install", "--plugins", "devin")
    row = "biff (local) punt-labs/biff#plugins/devin disabled"
    (native / "devin").write_text(row)
    args = ("--plugins", "devin") if command == "install" else ()
    assert "disabled" in cli(command, *args, code=1).lower()
    assert (native / "devin").read_text() == row
    assert "disabled" in cli("uninstall", "--plugins", "devin", code=1).lower()
    assert (native / "devin").read_text() == row


def test_inactive_devin_after_install_rolls_back(native: Path) -> None:
    (native / "inactive").touch()
    assert "inactive" in cli("install", "--plugins", "devin", code=1).lower()
    assert not (native / "devin").exists()
    assert not (native / ".punt-labs/biff/plugins/devin.json").exists()
    assert not (native / ".punt-labs/mcp-proxy/devin.toml").exists()


@pytest.mark.parametrize("command", ["doctor", "uninstall"])
def test_devin_cloud_receipt(native: Path, command: str) -> None:
    cli("install", "--plugins", "devin")
    receipt = native / ".punt-labs/biff/plugins/devin.json"
    data = json.loads(receipt.read_text())
    data["target"] = "cloud:" + data["target"]
    receipt.write_text(json.dumps(data))
    installed = native / "devin"
    installed.write_text("biff (cloud) punt-labs/biff#plugins/devin active")
    if command == "doctor":
        report = cli("doctor")
        assert "All required checks passed" in report
        assert "Devin Cloud: delivery unverified" in report
        assert "Devin CLI " not in report
        installed.write_text("biff (local) punt-labs/biff#plugins/devin active")
        assert "cloud" in cli("doctor", code=1)
        assert "cloud" in cli("uninstall", "--plugins", "devin", code=1)
        assert installed.exists() and receipt.exists()
    else:
        cli("uninstall", "--plugins", "devin")
        assert not installed.exists()
        assert not receipt.exists()


def test_misrouted_second_session_prevents_commit(native: Path) -> None:
    proxy = native / "bin/mcp-proxy"
    proxy.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "if '--hook' not in sys.argv:\n"
        "    print('mcp-proxy 0.7.0'); sys.exit()\n"
        "caller = dict(session_id='wrong',agent_id=os.environ['CLAUDE_PID'])\n"
        "update = {'updatedInput':{'_caller':caller}}\n"
        "print(json.dumps({'hookSpecificOutput':update}))\n"
    )
    assert "attribution" in cli("install", "--plugins", "claude", code=1)
    assert not (native / "claude").exists()
    assert not (native / ".punt-labs/mcp-proxy/biff.toml").exists()


def test_automatic_install_preserves_devin_checkout(native: Path) -> None:
    registration = "  biff   unversioned  /home/example/biff/plugins/devin"
    (native / "devin").write_text(registration)
    output = cli("install")
    assert "Selected plugins: claude,pi,opencode" in output
    assert "preserv" in output.lower()
    assert (native / "devin").read_text() == registration
    assert not (native / ".punt-labs/biff/plugins/devin.json").exists()


def test_github_marketplace(native: Path) -> None:
    (native / "market").write_text("github")
    cli("install", "--plugins", "claude")
    assert (native / "market").read_text() == "github"
    assert (native / "claude").is_file()


@pytest.mark.parametrize("args", [(), ("--verbose",)])
def test_doctor_isolates_a_stale_pi_receipt(
    native: Path, args: tuple[str, ...]
) -> None:
    cli("install", "--plugins", "pi,opencode")
    receipt = native / ".punt-labs/biff/plugins/pi.json"
    data = json.loads(receipt.read_text())
    data["target"] = "npm:@punt-labs/biff-pi@0.9.1"
    receipt.write_text(json.dumps(data))
    before = receipt.read_bytes()
    text = cli("doctor", *args, code=1)
    assert "0.9.1" in text and version("punt-biff") in text
    assert "biff install --plugins pi --dry-run" in text
    assert "Managed plugins: OpenCode" in text
    assert "agent tools" in text and "binding" in text and "wake" in text
    assert ("biffd token:" if args else "Daemon service") in text
    assert "All required checks passed" not in text
    assert receipt.read_bytes() == before


def test_doctor_reports_both_broken_hosts_and_daemon(native: Path) -> None:
    cli("install", "--plugins", "pi,opencode")
    (native / "pi").unlink()
    (native / "bad-config").touch()
    text = cli("doctor", "--verbose", code=1)
    assert "pi: expected" in text and "Invalid OpenCode configuration" in text
    assert "PRIVATE_VALUE" not in text
    assert "biffd token:" in text and "2 required check(s) failed" in text


def test_opencode_doctor_separates_live_checks_from_registration(native: Path) -> None:
    cli("install", "--plugins", "opencode")
    mcp = native / "mcp.json"
    probe = native / "diagnostic.json"
    mcp.write_text('{"data":[{"name":"biff","status":{"status":"connected"}}]}')
    state = {"bound": True, "fresh": True, "wake": False, "delivery": "push"}
    probe.write_text(json.dumps({"output": state}))
    report = cli("doctor")
    assert "agent tools: MCP connected" in report
    assert "binding: live" in report and "status: fresh" in report
    assert "wake: off" in report and "delivery: push" in report
    mcp.write_text('{"data":[]}')
    state.update(bound=False, fresh=False, wake=True, delivery="offline")
    probe.write_text(json.dumps({"output": state}))
    report = cli("doctor", "--verbose")
    assert "agent tools: MCP unavailable" in report and "binding: inactive" in report
    assert "status: unavailable" in report and "wake: on" in report
    probe.write_text('{"output":{"fresh":"PRIVATE_VALUE"}}')
    report = cli("doctor")
    assert "binding" in report and "unverified" in report
    assert "PRIVATE_VALUE" not in report and "status: fresh" not in report


def test_doctor_names_verified_hosts_without_an_install_plan(native: Path) -> None:
    cli("install", "--plugins", "pi,opencode")
    text = cli("doctor")
    assert str(native) not in text
    assert "Managed plugins: Pi, OpenCode" in text
    assert "Devin CLI " not in text
    assert "Selected plugins:" not in text
    assert "biffd token:" not in text
    assert "biffd token:" in cli("doctor", "--verbose")


def test_doctor_distinguishes_devin_receipt_from_delivery(native: Path) -> None:
    cli("install", "--plugins", "devin", "--non-interactive")
    for args in ((), ("--verbose",)):
        report = cli("doctor", *args)
        assert "Devin CLI 3000.17.20" in report
        assert "read_messages" in report
        assert "verify the mailbox" in report
        assert "/biff:status" in report
        assert "not a timer" in report
        assert "wake unverified" in report
    (native / ".punt-labs/mcp-proxy/devin.toml").unlink()
    assert "read_messages" not in cli("doctor", code=1)


def test_doctor_rejects_receipt_for_another_configuration(native: Path) -> None:
    cli("install", "--plugins", "pi")
    receipt = native / ".punt-labs/biff/plugins/pi.json"
    data = json.loads(receipt.read_text())
    data["configuration"] = "another profile"
    receipt.write_text(json.dumps(data))
    output = cli("doctor", code=1)
    assert "invalid receipt" in output
    assert "Managed plugins" not in output


def test_repeat_selection_preserves_preferences(native: Path) -> None:
    cli("install", "--plugins", "pi")
    saved = native / ".punt-labs/biff/excluded-plugins"
    first = saved.stat()
    cli("install", "--plugins", "pi")
    assert saved.stat().st_ino == first.st_ino
    assert saved.stat().st_mtime_ns == first.st_mtime_ns


def test_repeated_claude_selection_preserves_profile_metadata(native: Path) -> None:
    cli("install", "--plugins", "claude")
    paths = [native / ".punt-labs/mcp-proxy/biff.toml", native / ".punt-labs/biff/logs"]
    before = [path.stat().st_ctime_ns for path in paths]
    cli("install", "--plugins", "claude")
    assert [path.stat().st_ctime_ns for path in paths] == before


def test_machine_doctor_does_not_probe_an_untrusted_checkout(
    native: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = native / "untrusted"
    repo.mkdir()
    monkeypatch.chdir(repo)
    monkeypatch.setenv("PATH", f"{native}/bin:/usr/bin:/bin")
    for name in ("systemctl", "launchctl"):
        command = native / "bin" / name
        command.write_text('#!/bin/sh\ntouch "$HOME/contacted-manager"\nexit 1\n')
        command.chmod(0o700)
    ProcessRun(("git", "init", "-q"), timeout=10).require_text()
    assert "All required checks passed" in cli("install", "--plugins", "none")
    assert not (native / "contacted-manager").exists()
    assert not (repo / ".punt-labs").exists()


@pytest.mark.parametrize("failure", ["fail", "bad-doctor"])
@pytest.mark.parametrize("prior", [True, False])
def test_rollback(native: Path, failure: str, *, prior: bool) -> None:
    profile = native / ".punt-labs/mcp-proxy/biff.toml"
    backup = profile.with_suffix(".previous")
    old = b"# Managed by biff proxy-profile\n# old\n"
    if prior:
        profile.parent.mkdir(parents=True, mode=0o700)
        profile.parent.parent.chmod(0o700)
        profile.write_bytes(old)
        backup.write_bytes(old + b"# older\n")
    (native / failure).touch()
    output = cli("install", "--plugins", "claude,pi,opencode", code=1)
    assert "rollback" in output.lower()
    assert not any((native / n).exists() for n in VERSIONS)
    assert not (native / "market").exists()
    assert not (native / ".punt-labs/biff/excluded-plugins").exists()
    assert profile.exists() == backup.exists() == prior
    if prior:
        assert profile.read_bytes() == old
        assert backup.read_bytes() == old + b"# older\n"


def test_selective_removal(native: Path) -> None:
    cli("install", "--plugins", "claude,pi,devin")
    home = native / ".punt-labs/biff"
    shared = home / "service"
    shared.write_text("keep")
    profile = native / ".punt-labs/mcp-proxy/biff.toml"
    original = profile.read_bytes()
    cli("uninstall", "--plugins", "claude,devin")
    assert shared.read_text() == "keep"
    assert profile.read_bytes() == original
    assert set((home / "excluded-plugins").read_text().split(",")) == {
        "claude",
        "devin",
        "opencode",
    }
    cli("install")
    assert [n for n in VERSIONS if (native / n).exists()] == list(VERSIONS)
    assert "Plugin:" in cli("doctor")


def test_preflight_all(native: Path) -> None:
    (native / "logout").touch()
    assert "unauthenticated" in cli("install", "--plugins", "claude,devin", code=1)
    assert not (native / ".punt-labs").exists()
    assert not (native / "market").exists()


def test_selective_uninstall_leaves_unmanaged_files(native: Path) -> None:
    cli("install", "--plugins", "pi")
    (native / "devin").write_text("biff (local)")
    cli("uninstall", "--plugins", "devin")
    assert (native / "devin").read_text() == "biff (local)"
    assert (native / "pi").exists()
    cli("uninstall", "--plugins", "pi,pi", code=2)
    assert (native / "pi").exists()


def test_refuse_replaced_devin_source(native: Path) -> None:
    cli("install", "--plugins", "devin")
    replacement = "biff (local) example/other#plugins/devin"
    (native / "devin").write_text(replacement)
    assert "source" in cli("uninstall", "--plugins", "devin", code=1)
    assert (native / "devin").read_text() == replacement
    assert (native / ".punt-labs/biff/plugins/devin.json").exists()


def test_full_uninstall_includes_excluded_receipts(native: Path) -> None:
    cli("install", "--plugins", "claude,pi,opencode")
    cli("install", "--plugins", "none")
    cli("uninstall")
    assert not any((native / n).exists() for n in VERSIONS)
    assert not (native / ".punt-labs/mcp-proxy/biff.toml").exists()


def test_untrusted_receipt_cannot_authorize_removal(native: Path) -> None:
    cli("install", "--plugins", "pi")
    receipt = native / ".punt-labs/biff/plugins/pi.json"
    external = native / "external"
    receipt.rename(external)
    receipt.symlink_to(external)
    assert "unsafe" in cli("uninstall", "--plugins", "pi", code=1).lower()
    assert (native / "pi").exists()
    assert receipt.is_symlink()


def test_native_doctor_reports_drift(native: Path) -> None:
    cli("install", "--plugins", "pi")
    (native / "pi").unlink()
    assert "pi: expected" in cli("doctor", code=1)


def test_doctor_checks_excluded_owned_host(native: Path) -> None:
    cli("install", "--plugins", "pi")
    cli("install", "--plugins", "none")
    (native / "pi").unlink()
    assert "pi: expected" in cli("doctor", code=1)


def test_missing_host_does_not_prevent_other_cleanup(native: Path) -> None:
    cli("install", "--plugins", "claude,pi")
    executable = native / "bin/custom-claude"
    parked = executable.rename(native / "parked")
    profile = native / ".punt-labs/mcp-proxy/biff.toml"
    original = profile.read_bytes()
    output = cli("uninstall", code=1)
    assert "claude" in output
    assert "retry biff uninstall" in output
    assert "biffd" in output and "proxy profile" in output
    assert not (native / "pi").exists()
    assert profile.read_bytes() == original
    assert (native / ".punt-labs/biff/plugins/claude.json").exists()
    parked.rename(executable)
    cli("uninstall")
    assert not profile.exists()
    assert not (native / "claude").exists()


def test_full_uninstall_continues_after_native_refusal(native: Path) -> None:
    cli("install", "--plugins", "claude,devin,pi")
    logout = native / "logout"
    logout.touch()
    output = cli("uninstall", code=1)
    assert "unauthenticated" in output and "retry biff uninstall" in output
    assert [name for name in VERSIONS if (native / name).exists()] == ["devin"]
    profile = native / ".punt-labs/mcp-proxy/biff.toml"
    assert profile.exists()
    assert (native / ".punt-labs/biff/plugins/devin.json").exists()
    logout.unlink()
    cli("uninstall")
    assert not profile.exists()
    assert not (native / "devin").exists()


def test_legacy_plugin_with_managed_profile_survives_subset_until_removal(
    native: Path,
) -> None:
    legacy = native / "claude"
    legacy.write_text(version("punt-biff-claude-code"))
    registry = native / ".claude/plugins/installed_plugins.json"
    registry.parent.mkdir(parents=True, exist_ok=True)
    registry.write_text('{"plugins":{"biff@punt-labs":[{"version":"1.28.1"}]}}')
    cli("proxy-profile", "install")
    cli("install", "--plugins", "none")
    assert legacy.exists()
    cli("uninstall")
    assert not legacy.exists()


def test_legacy_uninstall_uses_override(native: Path) -> None:
    legacy = native / "claude"
    legacy.write_text(version("punt-biff-claude-code"))
    cli("uninstall")
    assert not legacy.exists()


def test_doctor_ignores_wrong_claude_identity(native: Path) -> None:
    binary(native / "bin/custom-claude", "unrelated app")
    assert "Plugin:" not in cli("doctor")


def test_doctor_checks_managed_proxy(native: Path) -> None:
    cli("install", "--plugins", "claude")
    (native / ".punt-labs/mcp-proxy/biff.toml").unlink()
    assert "proxy profile" in cli("doctor", code=1)


def test_devin_repair_and_selective_removal(native: Path) -> None:
    cli("install", "--plugins", "claude,devin")
    folder = native / ".punt-labs/mcp-proxy"
    claude = folder / "biff.toml"
    devin = folder / "devin.toml"
    command = native / "bin/mcp-proxy"
    original = claude.read_bytes(), command.read_bytes()
    devin.chmod(0o644)
    assert "devin.toml" in cli("doctor", code=1)
    cli("install", "--plugins", "devin")
    assert devin.stat().st_mode & 0o777 == 0o600
    devin.write_text("operator edits")
    cli("uninstall", "--plugins", "devin")
    assert not (native / "devin").exists()
    assert devin.read_text() == "operator edits"
    assert (claude.read_bytes(), command.read_bytes()) == original
    assert (native / "claude").exists()


def test_preflight_protects_existing_profile(native: Path) -> None:
    profile = native / ".punt-labs/mcp-proxy/biff.toml"
    profile.parent.mkdir(mode=0o700, parents=True)
    profile.parent.parent.chmod(0o700)
    profile.write_text("# my configuration")
    assert "unmanaged" in cli("install", "--plugins", "claude", code=1)
    assert profile.read_text() == "# my configuration"
    assert not (native / ".punt-labs/biff").exists()


def test_malformed_host_config_is_not_printed(native: Path) -> None:
    (native / "bad-config").touch()
    output = cli("install", "--plugins", "opencode", code=1)
    assert "PRIVATE_VALUE" not in output
    assert "Invalid OpenCode configuration" in output
    assert not (native / ".punt-labs").exists()


def test_legacy_uninstall_refuses_wrong_binary(native: Path) -> None:
    binary(native / "bin/custom-claude", "unrelated app")
    cli("uninstall", code=1)
    assert not (native / "actions").exists()
