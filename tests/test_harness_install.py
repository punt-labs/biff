"""Exercise native adapters without contacting registries or touching user homes."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable, Iterator
from importlib.metadata import version as pkg_version
from pathlib import Path

import pytest

from biff.cli.claude_install import ClaudeRegistration
from biff.cli.devin_upgrade import DEVIN_CURRENT
from biff.cli.harness_install import HarnessInstall
from biff.cli.harness_receipt import HarnessReceipt
from biff.cli.native_upgrade import NativeUpgrade
from biff.cli.pi_bundle import PiBundle
from biff.wire.process_run import ProcessRun

HOSTS = ("claude", "devin", "pi", "opencode")
URL = "https://github.com/punt-labs/claude-plugins.git"
PI = "npm:@punt-labs/biff-pi@1.2.3"
OC = "@punt-labs/biff-opencode@1.2.3"


def stub_current_claude(monkeypatch: pytest.MonkeyPatch) -> None:
    """Simulate a current user installation for machine filesystem tests."""
    hosts = Hosts()

    def verified(_plan: object) -> None:
        pass

    monkeypatch.setattr("biff.cli.bridge_policy.BridgePlan.verify", verified)
    hosts.market = True
    hosts.installed["claude"] = pkg_version("punt-biff-claude-code")

    def run(
        cmd: tuple[str, ...], **_kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        if cmd[0] == "mcp-proxy":
            output = "mcp-proxy 0.7.0"
        elif cmd[0] != "/usr/bin/claude":
            raise AssertionError(f"unexpected subprocess call: {cmd!r}")
        elif cmd[1] == "--version":
            output = "2.1.353 (Claude Code)"
        else:
            output = hosts.run(("claude", *cmd[1:]))
        return subprocess.CompletedProcess(cmd, 0, stdout=output)

    def healthy(_self: object) -> int:
        return 0

    monkeypatch.setattr("subprocess.run", run)
    monkeypatch.setattr("biff.cli.admin.DaemonDiagnostics.run", healthy)


def installer(*names: str) -> HarnessInstall:
    return HarnessInstall(names, version="1.2.3", claude_version="4.5.6")


class Hosts:
    def __init__(self, claude_version: str = "4.5.6") -> None:
        self.claude_version = claude_version
        self.installed: dict[str, str] = {}
        self.pi_extra = ""
        self.market = False
        self.auth = "Logged in as tester"
        self.mutations: list[str] = []
        self.fail = ""
        self.interrupt = ""
        self.scope = "user"
        self.mcp: dict[str, object] = {}
        self.configured: list[object] = []

    def run(self, argv: tuple[str, ...]) -> str:
        host = argv[0]
        cmd = " ".join(argv)
        value = self.installed.get(host, "")
        if cmd == "devin auth status":
            return self.auth
        if cmd == "opencode debug config --standalone":
            return json.dumps(
                [
                    {
                        "info": {
                            "mcp": {"servers": self.mcp},
                            "plugins": self.configured or [value],
                        }
                    }
                ]
            )
        if cmd == "claude plugin marketplace list --json":
            return json.dumps(
                [{"name": "punt-labs", "url": URL}] if self.market else []
            )
        if cmd == "claude plugin list --json":
            item = {
                "id": "biff@punt-labs",
                "scope": self.scope,
                "version": value,
                "enabled": True,
            }
            return json.dumps([item] if value else [])
        if cmd in {"devin plugins list", "opencode plugin list --standalone"}:
            return value
        if cmd == "pi list --no-approve":
            return f"User packages:\n  {value}{self.pi_extra}"
        return self.mutate(argv)

    def mutate(self, argv: tuple[str, ...]) -> str:
        host = argv[0]
        cmd = " ".join(argv)
        self.mutations.append(cmd)
        if "marketplace" in cmd:
            self.market = "add" in argv or (self.market and "update" in argv)
        elif "remove" in argv or "uninstall" in argv:
            del self.installed[host]
            if host == "pi":
                self.package.unlink(missing_ok=True)
        elif host == "claude":
            self.installed[host] = self.claude_version
        elif host == "devin":
            self.installed[host] = "biff (local) punt-labs/biff#plugins/devin"
        else:
            self.installed[host] = argv[2] if host == "pi" else argv[3]
            if host == "pi" and Path(argv[2]).is_absolute():
                return ""
            if host == "pi":
                self.package.parent.mkdir(parents=True, exist_ok=True)
                version = self.installed[host].rsplit("@", 1)[1]
                self.package.write_text(json.dumps({"version": version}))
        if self.fail and self.fail in cmd:
            raise RuntimeError("offline")
        if self.interrupt and self.interrupt in cmd:
            raise KeyboardInterrupt
        return ""

    @property
    def package(self) -> Path:
        return (
            Path.home() / ".pi/agent/npm/node_modules/@punt-labs/biff-pi/package.json"
        )


@pytest.fixture
def hosts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Hosts:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.delenv("PI_CODING_AGENT_DIR", raising=False)
    for name in (
        "CLAUDE_CONFIG_DIR",
        "OPENCODE_CONFIG_DIR",
        "OPENCODE_CONFIG",
        "XDG_DATA_HOME",
    ):
        monkeypatch.delenv(name, raising=False)
    hosts = Hosts()

    def run(self: ProcessRun) -> str:
        return hosts.run(self._argv)

    monkeypatch.setattr(ProcessRun, "require_text", run)
    return hosts


@pytest.mark.parametrize("mask", range(16))
def test_subsets(hosts: Hosts, mask: int) -> None:
    names = tuple(name for i, name in enumerate(HOSTS) if (1 << i) & mask)
    installer(*names).install()
    installer(*names).verify()
    changes = hosts.mutations.copy()
    installer(*names).install()
    assert hosts.mutations == changes
    assert set(hosts.installed) == set(names)
    installer(*names[:1]).remove()
    assert set(hosts.installed) == set(names[1:])
    installer(*names).remove()
    assert not hosts.installed


def test_local_and_pinned(hosts: Hosts) -> None:
    installer(*HOSTS).install()
    assert f"claude plugin marketplace add {URL}" in hosts.mutations
    assert "claude plugin install biff@punt-labs --scope user" in hosts.mutations
    assert "devin plugins install punt-labs/biff#plugins/devin --local --yes" in (
        hosts.mutations
    )
    assert f"pi install {PI} --no-approve" in hosts.mutations
    assert f"opencode plugin add {OC}" in hosts.mutations


def test_bundled_pi_install_upgrade_and_rollback(
    hosts: Hosts, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package = tmp_path / "pi-source"
    package.mkdir()
    monkeypatch.setattr(PiBundle, "SOURCE", package)
    for version in ("1.2.3", "1.2.4"):
        manifest = {"name": "@punt-labs/biff-pi", "version": version}
        (package / "package.json").write_text(json.dumps(manifest))
        (package / "index.ts").write_text(version)
        (package / "LICENSE").write_text("MIT")
        selection = HarnessInstall(("pi",), version=version, claude_version="4.5.6")
        selection.install()
        target = Path(hosts.installed["pi"])
        assert target.is_absolute() and (target / "index.ts").read_text() == version
        assert PiBundle(target.parent, str(target)).registered(
            f"    {target} (filtered)"
        ) == str(target)
        before = hosts.mutations.copy()
        HarnessInstall(("pi",), version=version, claude_version="4.5.6").install()
        assert before == hosts.mutations
    target.rename(tmp_path / "missing")
    HarnessInstall(("pi",), version="1.2.4", claude_version="4.5.6").install()
    assert (target / "index.ts").read_text() == "1.2.4"
    selection.rollback()
    old = Path(hosts.installed["pi"])
    assert (old / "index.ts").read_text() == "1.2.3"
    (old / "index.ts").write_text("edited")
    with pytest.raises(RuntimeError, match="integrity"):
        selection.remove()
    assert hosts.installed["pi"] == str(old)


def test_pi_preserves_npm_when_rollback_would_require_network(
    hosts: Hosts, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    installer("pi").install()
    before = hosts.mutations.copy()
    source = tmp_path / "bundle"
    source.mkdir()
    manifest = {"name": "@punt-labs/biff-pi", "version": "1.2.3"}
    for name in PiBundle.FILES:
        (source / name).write_text(json.dumps(manifest))
    monkeypatch.setattr(PiBundle, "SOURCE", source)
    assert "npm" in installer("pi").preflight(automatic=True)
    with pytest.raises(RuntimeError, match="npm"):
        installer("pi").install()
    assert hosts.mutations == before


@pytest.mark.parametrize("version", ["unversioned", "v1.29.1"])
def test_devin_normalized_source_requires_local_receipt(
    hosts: Hosts, version: str
) -> None:
    hosts.installed["devin"] = (
        f"  biff   {version}  https://github.com/punt-labs/biff#plugins/devin"
    )
    change = installer("devin")
    with pytest.raises(RuntimeError, match=r"local.*stays unmanaged"):
        change.install()
    HarnessReceipt("devin").record("punt-labs/biff#plugins/devin")
    change.verify()
    assert not hosts.mutations


def test_devin_header_does_not_hide_explicit_local_source(hosts: Hosts) -> None:
    hosts.installed["devin"] = (
        "Installed plugins\n\n  • biff (local) punt-labs/biff#plugins/devin active"
    )
    change = installer("devin")
    assert not change.preflight(automatic=True)
    change.verify()
    assert not hosts.mutations


def test_devin_rollback_keeps_original_failure(
    hosts: Hosts, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(_argv: tuple[str, ...]) -> str:
        hosts.installed["devin"] = "Installed plugins\n\n  • biff v1.29.1"
        raise RuntimeError("native write failed")

    monkeypatch.setattr(hosts, "mutate", fail)
    with pytest.raises(RuntimeError) as error:
        installer("devin").install()
    assert "native write failed" in str(error.value)
    assert "Rollback incomplete" in str(error.value)
    assert "devin update" in str(error.value)


def test_devin_rollback_after_local_registration(
    hosts: Hosts, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = hosts.mutate

    def fail_after_write(argv: tuple[str, ...]) -> str:
        result = original(argv)
        if argv[1:3] == ("plugins", "install"):
            assert argv[-2:] == ("--local", "--yes")
            hosts.installed["devin"] = (
                "  biff  unversioned  https://github.com/punt-labs/biff#plugins/devin"
            )
            raise RuntimeError("failed after registration")
        return result

    monkeypatch.setattr(hosts, "mutate", fail_after_write)
    with pytest.raises(RuntimeError, match="failed after registration"):
        installer("devin").install()
    assert hosts.mutations[-1] == "devin plugins remove biff --local"
    assert not hosts.installed


@pytest.mark.parametrize(
    "step",
    [
        "marketplace add",
        "plugin install",
        "plugins install",
        "pi install",
        "plugin add",
    ],
)
def test_failure_after_mutation(hosts: Hosts, step: str) -> None:
    hosts.fail = step
    with pytest.raises(RuntimeError, match="offline"):
        installer(*HOSTS).install()
    assert not hosts.installed
    assert not hosts.market


def test_auth_message_even_on_success(hosts: Hosts) -> None:
    hosts.auth = "Not logged in."
    with pytest.raises(RuntimeError, match="devin auth login"):
        installer(*HOSTS).install()
    assert not hosts.mutations


def test_do_not_adopt_user_package(hosts: Hosts) -> None:
    hosts.mutate(("pi", "install", PI))
    hosts.mutations.clear()
    installer("pi").install()
    installer("pi").remove()
    assert not hosts.mutations


def test_repair_and_rollback(hosts: Hosts) -> None:
    installer("pi", "opencode").install()
    del hosts.installed["pi"]
    change = installer("pi", "opencode")
    change.install()
    assert hosts.installed == {"pi": PI, "opencode": OC}
    change.rollback()
    assert hosts.installed == {"opencode": OC}


def test_managed(hosts: Hosts) -> None:
    hosts.scope = "managed"
    hosts.installed["claude"] = "4.5.6"
    with pytest.raises(RuntimeError, match="managed"):
        installer("claude").install()
    assert not hosts.mutations


def test_blocked(hosts: Hosts) -> None:
    hosts.installed["devin"] = "biff (blocked)"
    with pytest.raises(RuntimeError, match="blocked"):
        installer("devin").install()
    assert not hosts.mutations


def test_pi_missing_files(hosts: Hosts) -> None:
    installer("pi").install()
    hosts.package.unlink()
    with pytest.raises(RuntimeError, match="pi"):
        installer("pi").verify()
    installer("pi").install()
    assert hosts.package.exists()


def test_pi_legacy_link(hosts: Hosts, tmp_path: Path) -> None:
    root = tmp_path / ".pi/agent/extensions"
    root.mkdir(parents=True)
    target = tmp_path / "pi-tools/extensions/biff.ts"
    target.parent.mkdir(parents=True)
    target.write_text("legacy")
    link = root / "biff.ts"
    link.symlink_to(target)
    other = root / "other.ts"
    other.write_text("keep")
    hosts.fail = "pi install"
    with pytest.raises(RuntimeError, match="offline"):
        installer("pi").install()
    assert link.readlink() == target
    hosts.fail = ""
    installer("pi").install()
    assert not link.is_symlink()
    assert target.read_text() == "legacy"
    assert other.read_text() == "keep"
    installer("pi").remove()
    assert link.readlink() == target


def test_opencode_legacy_fixed_user(hosts: Hosts) -> None:
    hosts.mcp["biff"] = {"command": ["biff", "mcp", "--user", "alice"]}
    with pytest.raises(RuntimeError, match="fixed-user"):
        installer("pi", "opencode").install()
    assert not hosts.mutations


def test_opencode_preserves_customizations(hosts: Hosts, tmp_path: Path) -> None:
    config = tmp_path / ".config/opencode/opencode.jsonc"
    config.parent.mkdir(parents=True)
    content = '{ // preserve\n "mcp": {"other": {"enabled": false}},\n}'
    config.write_text(content)
    hosts.mcp["other"] = {"disabled": True}
    installer("opencode").install()
    installer("opencode").remove()
    assert config.read_text() == content


def test_unknown_selection(hosts: Hosts) -> None:
    with pytest.raises(RuntimeError, match="Unknown plugin"):
        installer("pi", "unknown").install()
    assert not hosts.mutations


def test_rollback_keeps_user_replacement(hosts: Hosts, tmp_path: Path) -> None:
    link = tmp_path / ".pi/agent/extensions/biff.ts"
    link.parent.mkdir(parents=True)
    link.symlink_to(tmp_path / "pi-tools/extensions/biff.ts")
    change = installer("pi")
    change.install()
    link.write_text("user")
    with pytest.raises(RuntimeError, match="Rollback incomplete"):
        change.rollback()
    assert link.read_text() == "user"
    assert not hosts.installed


def test_change_after_install(hosts: Hosts) -> None:
    change = installer("claude")
    change.install()
    hosts.installed["claude"] = "5.0.0"
    with pytest.raises(RuntimeError, match="Rollback incomplete"):
        change.rollback()
    assert hosts.installed["claude"] == "5.0.0"


def test_unverified_devin_scope(hosts: Hosts) -> None:
    hosts.installed["devin"] = "biff (unknown)"
    with pytest.raises(RuntimeError, match="local"):
        installer("devin").install()
    assert not hosts.mutations


def test_wrong_marketplace_release(hosts: Hosts) -> None:
    selection = HarnessInstall(("claude",), version="1.2.3", claude_version="4.5.7")
    with pytest.raises(RuntimeError, match=r"expected 4\.5\.7"):
        selection.install()
    assert not hosts.installed
    assert not hosts.market


def test_pinned_upgrade_and_undo(hosts: Hosts) -> None:
    installer("pi", "opencode").install()
    upgrade = HarnessInstall(
        ("pi", "opencode"), version="1.2.4", claude_version="4.5.6"
    )
    upgrade.install()
    assert all(v.endswith("@1.2.4") for v in hosts.installed.values())
    upgrade.rollback()
    assert hosts.installed == {"pi": PI, "opencode": OC}
    installer("pi", "opencode").remove()
    assert not hosts.installed


def test_native_signed_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path))
    devin = tmp_path / "devin"
    devin.write_text(
        '#!/bin/sh\ntest "$*" = "auth status" || exit 1\necho Not logged in.\n'
    )
    devin.chmod(0o700)
    with pytest.raises(RuntimeError, match="devin auth login"):
        installer("devin").install()
    assert not (tmp_path / ".punt-labs").exists()


@pytest.mark.parametrize(
    "step",
    [
        "marketplace add",
        "plugin install",
        "plugins install",
        "pi install",
        "plugin add",
    ],
)
def test_interrupt_after_mutation(hosts: Hosts, step: str) -> None:
    hosts.interrupt = step
    with pytest.raises(KeyboardInterrupt):
        installer(*HOSTS).install()
    assert not hosts.installed
    assert not hosts.market


def test_failed_remove_restores_receipts(hosts: Hosts) -> None:
    installer(*HOSTS).install()
    original = hosts.installed.copy()
    hosts.fail = "pi remove"
    with pytest.raises(RuntimeError, match="offline"):
        installer("devin", "pi").remove()
    assert hosts.installed == original
    hosts.fail = ""
    installer(*HOSTS).remove()
    assert not hosts.installed


def test_removal_rollback_restores_pi_receipt_despite_new_bridge(hosts: Hosts) -> None:
    installer("pi", "opencode").install()
    hosts.pi_extra = "\n  git:github.com/punt-labs/pi-tools"
    hosts.fail = "opencode plugin remove"
    with pytest.raises(RuntimeError, match="offline") as failure:
        installer("pi", "opencode").remove()
    assert "Rollback incomplete" not in str(failure.value)
    assert hosts.installed["pi"] == HarnessReceipt("pi").owned() == PI
    hosts.fail = ""
    installer("pi", "opencode").remove()
    assert not hosts.installed


def test_removal_preflight_before_first_mutation(hosts: Hosts) -> None:
    installer("claude", "pi").install()
    hosts.mutations.clear()
    hosts.installed["pi"] = "npm:@punt-labs/biff-pi@9.9.9"
    with pytest.raises(RuntimeError, match="preserve user installation"):
        installer("claude", "pi").remove()
    assert hosts.mutations == []


def test_duplicate_native_request(hosts: Hosts) -> None:
    with pytest.raises(RuntimeError, match="Duplicate"):
        installer("devin", "devin").install()
    assert not hosts.mutations


@pytest.mark.parametrize(("host", "spec"), [("pi", PI), ("opencode", OC)])
@pytest.mark.parametrize(
    "version",
    [
        "latest",
        "^1.2.3",
        "~1.2",
        "1.x",
        ">=1.2.3",
        "1.2.3 || 2.0.0",
        "1.2.3/private-data",
        "",
    ],
)
def test_foreign_npm_spec(hosts: Hosts, host: str, spec: str, version: str) -> None:
    original = spec.rsplit("@", 1)[0] + "@" + version
    hosts.installed[host] = original
    change = installer("claude", host)
    with pytest.raises(RuntimeError, match="preserve user installation") as raised:
        change.preflight()
    assert "private-data" not in str(raised.value)
    with pytest.raises(RuntimeError):
        change.install()
    assert hosts.installed == {host: original}
    assert not hosts.mutations
    assert not (Path.home() / ".punt-labs").exists()


def test_foreign_spec_after_install(hosts: Hosts) -> None:
    installer("pi").install()
    hosts.installed["pi"] = PI.rsplit("@", 1)[0] + "@latest"
    hosts.mutations.clear()
    with pytest.raises(RuntimeError, match="preserve user installation"):
        installer("pi").remove()
    assert not hosts.mutations
    assert (Path.home() / ".punt-labs/biff/plugins/pi.json").exists()


DEVIN_SOURCE = "https://github.com/punt-labs/biff#plugins/devin"


def test_devin_plugin_update(
    hosts: Hosts, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    hosts.installed["devin"] = f"biff v1.1.0 {DEVIN_SOURCE}"
    plan = installer("devin")

    def update(argv: tuple[str, ...]) -> str:
        hosts.mutations.append(" ".join(argv))
        hosts.installed["devin"] = f"biff v1.2.3 {DEVIN_SOURCE}"
        return ""

    monkeypatch.setattr(hosts, "mutate", update)
    assert "devin plugins update biff" in plan.upgrade(dry_run=True)
    assert not hosts.mutations and not capsys.readouterr().out
    assert plan.upgrade(dry_run=False) == DEVIN_CURRENT
    assert plan.upgrade(dry_run=True) == DEVIN_CURRENT
    assert plan.upgrade(dry_run=False) == DEVIN_CURRENT
    assert hosts.mutations == ["devin plugins update biff"]
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1 and "account" in lines[0]
    assert not HarnessReceipt("devin").owned()
    assert "unmanaged" in plan.preflight(automatic=True)


@pytest.mark.parametrize(
    "row",
    [
        f"biff v1.1.0 {DEVIN_SOURCE} disabled",
        f"biff v1.1.0 {DEVIN_SOURCE} managed",
        f"biff v1.1.0 {DEVIN_SOURCE}x",
        f"biff v1.1.0 {DEVIN_SOURCE}\nbiff v1.1.0 /checkout",
        "biff v1.1.0 /checkout",
        "biff (cloud) v1.1.0 punt-labs/biff#plugins/devin",
        f"biff unversioned {DEVIN_SOURCE}",
    ],
)
def test_devin_preserves_unverified(hosts: Hosts, row: str) -> None:
    hosts.installed["devin"] = row
    plan = installer("devin")
    with pytest.raises(RuntimeError):
        plan.upgrade(dry_run=True)
    assert plan.upgrade(dry_run=False) != DEVIN_CURRENT
    assert not hosts.mutations


def test_devin_rejects_noop_update(
    hosts: Hosts, monkeypatch: pytest.MonkeyPatch
) -> None:
    hosts.installed["devin"] = f"biff v1.0.0 {DEVIN_SOURCE}"

    def noop(argv: tuple[str, ...]) -> str:
        hosts.mutations.append(" ".join(argv))
        return ""

    monkeypatch.setattr(hosts, "mutate", noop)
    result = installer("devin").upgrade(dry_run=False)
    assert result and result != DEVIN_CURRENT
    assert len(hosts.mutations) == 1


@pytest.mark.parametrize("dry_run", [True, False])
def test_signed_out_devin_names_the_login_command(
    hosts: Hosts, *, dry_run: bool
) -> None:
    hosts.auth = "Not logged in"
    plan = installer("devin")
    if dry_run:
        with pytest.raises(RuntimeError, match="run devin auth login"):
            plan.upgrade(dry_run=True)
    else:
        assert "run devin auth login" in plan.upgrade(dry_run=False)
    assert not hosts.mutations


def test_devin_upgrade_process(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    devin = tmp_path / "custom-devin"
    devin.write_text(
        f"#!{sys.executable}\n"
        """import sys
from pathlib import Path
assert Path.cwd() == Path.home()
state = Path('state')
command = ' '.join(sys.argv[1:])
if command == 'auth status':
    print('Logged in as tester')
elif command == 'plugins list':
    print(state.read_text())
elif command == 'plugins update biff':
    state.write_text(state.read_text().replace('1.0.0', '1.2.3'))
else:
    sys.exit(2)
"""
    )
    devin.chmod(0o700)
    (tmp_path / "state").write_text(f"biff v1.0.0 {DEVIN_SOURCE}")
    plan = HarnessInstall(
        ("devin",),
        version="1.2.3",
        claude_version="1.0.0",
        executables={"devin": str(devin)},
    )
    assert plan.upgrade(dry_run=False) == DEVIN_CURRENT
    assert not HarnessReceipt("devin").owned()


@pytest.mark.parametrize("entry", ["  • biff v1.1.0", "  • other v1.1.0"])
def test_devin_application_is_never_updated(hosts: Hosts, entry: str) -> None:
    hosts.installed["devin"] = f"Installed plugins\n{entry}"
    plan = installer("devin")
    with pytest.raises(RuntimeError, match="run devin update"):
        plan.upgrade(dry_run=True)
    assert "run devin update" in plan.upgrade(dry_run=False)
    assert not hosts.mutations


def test_claude_market_already_refreshed_plugin(
    hosts: Hosts, monkeypatch: pytest.MonkeyPatch
) -> None:
    hosts.market = True
    hosts.installed["claude"] = "4.4.0"

    def update(argv: tuple[str, ...]) -> str:
        assert argv == ("claude", "plugin", "marketplace", "update", "punt-labs")
        hosts.installed["claude"] = hosts.claude_version
        return ""

    monkeypatch.setattr(hosts, "mutate", update)
    assert not installer("claude").upgrade(dry_run=False)
    assert not HarnessReceipt("claude").owned()


@pytest.mark.parametrize("state", ["disabled", "duplicate", "foreign", "managed"])
def test_claude_protected_inventory(
    hosts: Hosts, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    hosts.market = True
    hosts.installed["claude"] = "4.3.0"
    run = hosts.run

    def inventory(argv: tuple[str, ...]) -> str:
        result = run(argv)
        if argv != ("claude", "plugin", "list", "--json"):
            return result
        rows = json.loads(result)
        if state == "duplicate":
            rows *= 2
        elif state == "disabled":
            rows[0]["enabled"] = False
        elif state == "managed":
            rows[0]["scope"] = "managed"
        else:
            rows[0]["id"] = "biff@other"
        return json.dumps(rows)

    monkeypatch.setattr(hosts, "run", inventory)
    plan = installer("claude")
    with pytest.raises(RuntimeError):
        plan.upgrade(dry_run=True)
    assert plan.upgrade(dry_run=False)
    assert not hosts.mutations


def test_devin_upgrade_preserves_explicit_scope(hosts: Hosts) -> None:
    hosts.installed["devin"] = f"biff v1.0.0 {DEVIN_SOURCE}"
    cloud = HarnessInstall(
        ("devin",), version="1.2.3", claude_version="1.0.0", devin_scope="cloud"
    )
    assert not cloud.upgrade(dry_run=True)
    assert not cloud.upgrade(dry_run=False)
    hosts.installed["devin"] = f"biff v1.2.3 {DEVIN_SOURCE}"
    HarnessReceipt("devin").record("punt-labs/biff#plugins/devin")
    assert not installer("devin").upgrade(dry_run=False)
    assert not hosts.mutations


def when_starting(monkeypatch: pytest.MonkeyPatch, change: Callable[[], None]) -> None:
    """Change the host between the first check and the command that updates it."""

    def start(self: NativeUpgrade, _operation: str) -> None:
        assert not self.dry_run
        change()

    monkeypatch.setattr(NativeUpgrade, "start", start)


@pytest.mark.parametrize("when", ["start", "update"])
def test_devin_account_changed(
    hosts: Hosts, monkeypatch: pytest.MonkeyPatch, when: str
) -> None:
    hosts.installed["devin"] = f"biff v1.1.0 {DEVIN_SOURCE}"

    def switch() -> None:
        if when == "start":
            hosts.auth = "Logged in as someone else"

    def update(argv: tuple[str, ...]) -> str:
        hosts.mutations.append(" ".join(argv))
        hosts.auth = "Logged in as someone else"
        hosts.installed["devin"] = f"biff v1.2.3 {DEVIN_SOURCE}"
        return ""

    monkeypatch.setattr(hosts, "mutate", update)
    when_starting(monkeypatch, switch)
    result = installer("devin").upgrade(dry_run=False)
    assert "account changed" in result
    assert hosts.mutations == ([] if when == "start" else ["devin plugins update biff"])


def test_devin_account_must_be_identifiable(hosts: Hosts) -> None:
    hosts.installed["devin"] = f"biff v1.0.0 {DEVIN_SOURCE}"
    hosts.auth = "Logged in"
    assert "account" in installer("devin").upgrade(dry_run=False)
    assert not hosts.mutations


@pytest.mark.parametrize("team", ["other", "team\n  Team ID: other"])
def test_devin_team_changed_at_start(
    hosts: Hosts, monkeypatch: pytest.MonkeyPatch, team: str
) -> None:
    hosts.installed["devin"] = f"biff v1.0.0 {DEVIN_SOURCE}"
    hosts.auth = "Logged in as tester\n  Team ID: team"

    def switch() -> None:
        hosts.auth = f"Logged in as tester\n  Team ID: {team}"

    when_starting(monkeypatch, switch)
    assert "changed" in installer("devin").upgrade(dry_run=False)
    assert not hosts.mutations


def test_devin_account_changed_at_start(
    hosts: Hosts, monkeypatch: pytest.MonkeyPatch
) -> None:
    hosts.installed["devin"] = f"biff v1.0.0 {DEVIN_SOURCE}"

    def switch() -> None:
        hosts.auth = "Logged in (API token).\n  User ID: second\n  Team ID: team"

    hosts.auth = "Logged in (API token).\n  User ID: first\n  Team ID: team"
    when_starting(monkeypatch, switch)
    result = installer("devin").upgrade(dry_run=False)
    assert "changed" in result
    assert not hosts.mutations


def test_no_external_updates_inside_rollback_window(hosts: Hosts) -> None:
    plan = installer("claude")
    plan.install()
    with pytest.raises(RuntimeError, match="rollback"):
        plan.upgrade(dry_run=False)
    plan.rollback()
    assert "claude" not in hosts.installed


def test_update_records_actual_marketplace_release(hosts: Hosts) -> None:
    hosts.market = True
    hosts.installed["claude"] = "4.5.2"
    receipt = HarnessReceipt("claude")
    receipt.record("4.5.2")
    registration = ClaudeRegistration(lambda *args: hosts.run(("claude", *args)))
    with pytest.raises(
        NativeUpgrade.NewerReleaseError, match=r"kept 4\.5\.6; .* 4\.5\.5"
    ):
        registration.upgrade(NativeUpgrade(dry_run=False), "4.5.5", receipt)
    assert receipt.owned() == registration.current() == "4.5.6"
    hosts.claude_version = "4.5.7"
    registration.upgrade(NativeUpgrade(dry_run=False), "4.5.7", receipt)
    assert receipt.owned() == "4.5.7"


def test_native_claude_upgrade(
    hosts: Hosts, capsys: pytest.CaptureFixture[str]
) -> None:
    hosts.market = True
    hosts.installed["claude"] = "4.5.2"
    receipt = HarnessReceipt("claude")
    receipt.record("4.5.2")
    plan = installer("claude")
    assert "would" in plan.upgrade(dry_run=True)
    assert not hosts.mutations and not capsys.readouterr().out
    assert not plan.upgrade(dry_run=False)
    plan.rollback()
    plan.verify(managed=True)
    assert not plan.upgrade(dry_run=False)
    assert capsys.readouterr().out.count("Updating: ") == 1
    assert hosts.mutations == [
        "claude plugin marketplace update punt-labs",
        "claude plugin update biff@punt-labs --scope user",
    ]


@pytest.mark.parametrize("name", ["claude", "devin"])
def test_newer_plugin_is_kept(hosts: Hosts, name: str) -> None:
    hosts.market = True
    hosts.installed["claude"] = "4.5.10"
    hosts.installed["devin"] = f"biff v1.20.0 {DEVIN_SOURCE}"
    for dry_run in (True, False):
        with pytest.raises(NativeUpgrade.NewerReleaseError, match="refusing"):
            installer(name).upgrade(dry_run=dry_run)
    assert not hosts.mutations


@pytest.mark.parametrize("version", ["4.5.6", "4.5.5-rc1"])
def test_claude_no_downgrade_or_guess(hosts: Hosts, version: str) -> None:
    hosts.market = True
    hosts.installed["claude"] = version
    installer("claude").upgrade(dry_run=False)
    assert not hosts.mutations


def test_claude_refresh_requires_verified_market_and_release(hosts: Hosts) -> None:
    hosts.installed["claude"] = "4.5.2"
    plan = installer("claude")
    assert plan.upgrade(dry_run=False)
    assert not hosts.mutations
    hosts.market = True
    hosts.claude_version = "4.5.3"
    assert "4.5.3" in plan.upgrade(dry_run=False)
    assert not HarnessReceipt("claude").owned()


def test_claude_upgrade_is_rejected_before_any_mutation(hosts: Hosts) -> None:
    installer("claude").install()
    hosts.mutations.clear()
    hosts.claude_version = "4.5.7"
    change = HarnessInstall(("pi", "claude"), version="1.2.4", claude_version="4.5.7")
    with pytest.raises(RuntimeError, match="rollback"):
        change.preflight()
    with pytest.raises(RuntimeError, match="rollback"):
        change.install()
    assert hosts.installed == {"claude": "4.5.6"}
    assert not hosts.mutations


@pytest.mark.parametrize(
    ("host", "variable"),
    [
        ("pi", "PI_CODING_AGENT_DIR"),
        ("claude", "CLAUDE_CONFIG_DIR"),
        ("opencode", "XDG_CONFIG_HOME"),
        ("opencode", "OPENCODE_CONFIG_DIR"),
        ("opencode", "OPENCODE_CONFIG"),
        ("devin", "XDG_DATA_HOME"),
        ("devin", "XDG_CONFIG_HOME"),
    ],
)
def test_receipt_scope(
    hosts: Hosts, monkeypatch: pytest.MonkeyPatch, host: str, variable: str
) -> None:
    selection = installer(host)
    selection.install()
    receipt = Path.home() / f".punt-labs/biff/plugins/{host}.json"
    original = receipt.read_bytes()
    hosts.mutations.clear()
    monkeypatch.setenv(variable, str(Path.home() / "private-directory"))
    with pytest.raises(RuntimeError, match="configuration") as raised:
        installer(host).remove()
    assert "private-directory" not in str(raised.value)
    upgrade = HarnessInstall((host,), version="1.2.4", claude_version="4.5.7")
    with pytest.raises(RuntimeError, match="configuration"):
        upgrade.install()
    with pytest.raises(RuntimeError, match="configuration"):
        selection.rollback()
    assert not hosts.mutations
    assert receipt.read_bytes() == original
    monkeypatch.delenv(variable)
    installer(host).remove()
    assert not hosts.installed


def test_receipt_tracks_resolved_root(
    hosts: Hosts, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    alias = tmp_path / "link"
    original = tmp_path / "private-root"
    original.mkdir()
    alias.symlink_to(original)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(alias))
    installer("claude").install()
    receipt = tmp_path / ".punt-labs/biff/plugins/claude.json"
    assert "private-root" not in receipt.read_text()
    alias.unlink()
    alias.symlink_to(tmp_path / "other")
    hosts.mutations.clear()
    with pytest.raises(RuntimeError, match="configuration"):
        installer("claude").remove()
    assert not hosts.mutations
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(original))
    installer("claude").remove()
    assert not hosts.installed


def test_unbound_receipt_is_not_proof_of_ownership(
    hosts: Hosts, tmp_path: Path
) -> None:
    hosts.installed["opencode"] = OC
    receipt = tmp_path / ".punt-labs/biff/plugins/opencode.json"
    receipt.parent.mkdir(parents=True)
    receipt.write_text(json.dumps({"host": "opencode", "target": OC}))
    with pytest.raises(RuntimeError, match="configuration"):
        installer("opencode").remove()
    assert not hosts.mutations
    assert receipt.exists()


@pytest.mark.parametrize("version", ["latest", "^1.2.3", "1.2.4"])
def test_configured_opencode_spec_conflicts_with_inventory(
    hosts: Hosts, version: str
) -> None:
    installer("opencode").install()
    hosts.configured = [f"@punt-labs/biff-opencode@{version}"]
    hosts.mutations.clear()
    with pytest.raises(RuntimeError, match="preserve user installation"):
        installer("opencode").preflight()
    with pytest.raises(RuntimeError, match="preserve user installation"):
        installer("opencode").remove()
    assert not hosts.mutations


def test_rollback_after_opencode_writes_config_but_fails_to_load(
    hosts: Hosts, monkeypatch: pytest.MonkeyPatch
) -> None:
    def mutate(argv: tuple[str, ...]) -> str:
        if "add" in argv:
            hosts.configured = [argv[-1]]
            raise RuntimeError("package offline")
        assert "remove" in argv and hosts.configured == [argv[-1]]
        hosts.configured.clear()
        return ""

    monkeypatch.setattr(hosts, "mutate", mutate)
    with pytest.raises(RuntimeError, match="package offline"):
        installer("opencode").install()
    assert not hosts.configured


def test_configured_opencode_not_yet_loaded(hosts: Hosts) -> None:
    hosts.configured = ["@punt-labs/biff-opencode@latest"]
    with pytest.raises(RuntimeError, match="preserve user installation"):
        installer("opencode").install()


def test_opencode_cold_inventory_requires_complete_installed_package(
    hosts: Hosts, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    hosts.configured = [OC]
    package = (
        tmp_path / "cache/opencode/npm" / OC / "1/node_modules/@punt-labs/biff-opencode"
    )
    package.mkdir(parents=True)
    manifest = {
        "name": "@punt-labs/biff-opencode",
        "version": "1.2.3",
        "exports": {".": "./server.ts", "./tui": "./tui.ts", "./rpc": "./rpc.ts"},
    }
    (package / "package.json").write_text(json.dumps(manifest))
    for name in ("server.ts", "tui.ts"):
        (package / name).touch()
    with pytest.raises(RuntimeError, match="inventory differs"):
        installer("opencode").verify()
    (package / "rpc.ts").touch()
    installer("opencode").verify()
    assert not hosts.mutations
    assert not hosts.mutations


def test_opencode_package_with_options(hosts: Hosts) -> None:
    hosts.configured = [["@punt-labs/biff-opencode@^1.0", {"private": "private-data"}]]
    with pytest.raises(RuntimeError, match="preserve user installation") as raised:
        installer("opencode").install()
    assert "private-data" not in str(raised.value)
    assert not hosts.mutations


def test_legacy_server_does_not_block_selective_removal(hosts: Hosts) -> None:
    installer("opencode").install()
    hosts.mcp["biff"] = {"command": ["biff", "mcp", "--user", "alice"]}
    installer("opencode").remove()
    assert not hosts.installed


def test_irrelevant_host_scope_change(
    hosts: Hosts, monkeypatch: pytest.MonkeyPatch
) -> None:
    installer("pi").install()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/unused")
    installer("pi").remove()
    assert not hosts.installed


@pytest.mark.parametrize("host", ["pi", "opencode"])
@pytest.mark.parametrize("kind", ["directory", "entrypoint", "file_url"])
def test_local_package_conflict(
    hosts: Hosts, tmp_path: Path, host: str, kind: str
) -> None:
    package = tmp_path / "private checkout"
    (package / "dist").mkdir(parents=True)
    entry = package / "dist/index.js"
    entry.write_text("// local")
    manifest = package / "package.json"
    metadata = json.dumps({"name": f"@punt-labs/biff-{host}", "version": "1.2.3"})
    manifest.write_text(metadata)
    source = {
        "directory": str(package),
        "entrypoint": str(entry),
        "file_url": entry.as_uri(),
    }[kind]
    if host == "opencode":
        hosts.configured = [[source, {"private": "private-data"}]]
    else:
        hosts.installed[host] = source
    with pytest.raises(RuntimeError, match="preserve user installation") as exc:
        installer("claude", host).install()
    assert "private" not in str(exc.value)
    installer(host).remove()
    assert not hosts.mutations
    assert not (tmp_path / ".punt-labs").exists()
    assert manifest.read_text() == metadata


@pytest.mark.parametrize("host", ["pi", "opencode"])
def test_local_package_replaces_owned(hosts: Hosts, tmp_path: Path, host: str) -> None:
    installer(host).install()
    hosts.mutations.clear()
    (tmp_path / "package.json").write_text(
        json.dumps({"name": f"@punt-labs/biff-{host}"})
    )
    hosts.installed[host] = str(tmp_path)
    with pytest.raises(RuntimeError, match="preserve user installation"):
        installer(host).remove()
    assert not hosts.mutations
    assert (tmp_path / f".punt-labs/biff/plugins/{host}.json").exists()


def test_pi_resolved_path_is_not_a_second_source(hosts: Hosts) -> None:
    installer("pi").install()
    hosts.package.write_text(
        json.dumps({"name": "@punt-labs/biff-pi", "version": "1.2.3"})
    )
    hosts.installed["pi"] = f"{PI}\n    {hosts.package.parent}"
    hosts.mutations.clear()
    installer("pi").install()
    assert not hosts.mutations


def test_pi_relative_checkout_preserves_resolved_source(
    hosts: Hosts, tmp_path: Path
) -> None:
    manual = tmp_path / "personal plugin"
    manual.mkdir()
    (manual / "package.json").write_text(json.dumps({"name": "@punt-labs/biff-pi"}))
    hosts.installed["pi"] = f"../../personal plugin\n    {manual}"
    change = installer("pi")
    assert "preserve user installation" in change.preflight(automatic=True)
    with pytest.raises(RuntimeError, match="preserve user installation"):
        change.install()
    assert not hosts.mutations


@pytest.mark.parametrize(
    "source", ["npm:@punt-labs/pi-tools", "git:github.com/punt-labs/pi-tools", "local"]
)
def test_pi_tools_default_bridge(hosts: Hosts, tmp_path: Path, source: str) -> None:
    root = tmp_path / "tools"
    root.mkdir()
    manifest = {
        "name": "@punt-labs/pi-tools",
        "pi": {"extensions": ["./extensions/biff-bridge.ts", "./extensions/other.ts"]},
    }
    (root / "package.json").write_text(json.dumps(manifest))
    source = str(root) if source == "local" else source
    settings = tmp_path / ".pi/agent/settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"packages": [source], "other": "private-data"}))
    hosts.installed["pi"] = source
    before = settings.read_bytes()
    with pytest.raises(RuntimeError, match=r"pi config.*biff-bridge") as exc:
        installer("claude", "pi").install()
    assert "private" not in str(exc.value)
    assert settings.read_bytes() == before
    assert not hosts.mutations
    settings.write_text(
        json.dumps(
            {
                "packages": [
                    {"source": source, "extensions": ["-extensions/biff-bridge.ts"]}
                ]
            }
        )
    )
    hosts.installed["pi"] += " (filtered)"
    filtered = settings.read_bytes()
    installer("pi").install()
    assert settings.read_bytes() == filtered
    assert hosts.mutations == [f"pi install {PI} --no-approve"]


@pytest.mark.parametrize(
    "source",
    [
        "absolute",
        "uri",
        "../../pi-tools",
        "git:github.com/punt-labs/pi-tools",
        "npm:@punt-labs/pi-tools",
    ],
)
def test_unfiltered_pi_tools_without_bridge_can_coexist(
    hosts: Hosts, tmp_path: Path, source: str
) -> None:
    root = tmp_path / "pi-tools"
    extensions = root / "extensions"
    extensions.mkdir(parents=True)
    (extensions / "keep.ts").write_text("export default function keep() {}")
    manifest = {"name": "@punt-labs/pi-tools", "pi": {"extensions": ["extensions"]}}
    (root / "package.json").write_text(json.dumps(manifest))
    source = {"absolute": str(root), "uri": root.as_uri()}.get(source, source)
    settings = tmp_path / ".pi/agent/settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"packages": [source]}))
    hosts.installed["pi"] = f"{source}\n    {root}"
    before = settings.read_bytes()
    bridge = extensions / "biff-bridge.ts"
    bridge.write_text("export default function bridge() {}")
    with pytest.raises(RuntimeError, match="biff-bridge"):
        installer("pi").install()
    assert not hosts.mutations
    bridge.rename(tmp_path / "old-bridge.ts")
    installer("pi").install()
    assert hosts.mutations == [f"pi install {PI} --no-approve"]
    assert settings.read_bytes() == before


@pytest.mark.parametrize(
    "source", ["../../pi-tools", "git:github.com/team/agent-tools"]
)
def test_pi_tools_checks_the_original_filter_and_resolved_package(
    hosts: Hosts, tmp_path: Path, source: str
) -> None:
    root = tmp_path / "renamed"
    extensions = root / "extensions"
    extensions.mkdir(parents=True)
    manifest = {"name": "@punt-labs/pi-tools", "pi": {"extensions": ["./extensions"]}}
    (root / "package.json").write_text(json.dumps(manifest))
    (extensions / "every.ts").write_text("export default function every() {}")
    bridge = extensions / "biff-bridge.ts"
    bridge.write_text("export default function bridge() {}")
    hosts.installed["pi"] = f"{source}\n    {root}"
    with pytest.raises(RuntimeError, match="biff-bridge"):
        installer("pi").install()
    assert not hosts.mutations
    settings = tmp_path / ".pi/agent/settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    entry = {"source": source, "extensions": ["-extensions/biff-bridge.ts"]}
    settings.write_text(json.dumps({"packages": [source, entry]}))
    assert "biff-bridge" in installer("pi").preflight(automatic=True)
    settings.write_text(json.dumps({"packages": [entry, source]}))
    hosts.installed["pi"] = f"{source} (filtered)\n    {root}"
    assert "biff-bridge" not in installer("pi").preflight(automatic=True)
    settings.write_text(json.dumps({"packages": [source]}))
    hosts.installed["pi"] = f"{source}\n    {root}"
    bridge.rename(tmp_path / "removed.ts")
    installer("pi").install()
    assert hosts.mutations == [f"pi install {PI} --no-approve"]


def test_verify_rechecks_pi_tools_after_a_checkout_switch(
    hosts: Hosts, tmp_path: Path
) -> None:
    installer("pi").install()
    root = tmp_path / "pi-tools"
    folder = root / "extensions"
    folder.mkdir(parents=True)
    (folder / "every.ts").touch()
    manifest = {"name": "@punt-labs/pi-tools", "pi": {"extensions": ["extensions"]}}
    (root / "package.json").write_text(json.dumps(manifest))
    hosts.installed["pi"] = f"{PI}\n  {root}"
    installer("pi").verify()
    (folder / "biff-bridge.ts").touch()
    with pytest.raises(RuntimeError, match="biff-bridge"):
        installer("pi").verify()


def test_unrelated_broken_remote_package_warns_without_blocking_pi(
    hosts: Hosts, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    root = tmp_path / "other"
    root.mkdir()
    (root / "package.json").write_text("{")
    hosts.installed["pi"] = f"git:github.com/team/other\n    {root}"
    assert not installer("pi").preflight(automatic=True)
    assert "package.json" in caplog.text


def test_missing_remote_package_warns_without_blocking_pi(
    hosts: Hosts, caplog: pytest.LogCaptureFixture
) -> None:
    hosts.installed["pi"] = "git:github.com/team/unknown"
    assert not installer("pi").preflight(automatic=True)
    assert "could not inspect" in caplog.text


@pytest.mark.parametrize("broken", ["package.json", "settings.json", "extensions"])
def test_pi_bridge_inspection_names_the_unreadable_path(
    hosts: Hosts, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    root = tmp_path / "pi-tools"
    directory = root / "extensions"
    directory.mkdir(parents=True)
    hosts.installed["pi"] = str(root)
    manifest = {"name": "@punt-labs/pi-tools", "pi": {"extensions": ["extensions"]}}
    (root / "package.json").write_text(json.dumps(manifest))
    if broken == "extensions":
        original = Path.iterdir

        def denied(path: Path) -> Iterator[Path]:
            if path == directory:
                raise PermissionError("private-data")
            return original(path)

        monkeypatch.setattr(Path, "iterdir", denied)
    else:
        parent = root if broken == "package.json" else tmp_path / ".pi/agent"
        parent.mkdir(parents=True, exist_ok=True)
        (parent / broken).write_text("{private-data")
    with pytest.raises(RuntimeError, match=broken) as error:
        installer("pi").install()
    assert "private-data" not in str(error.value)
    assert not hosts.mutations


@pytest.mark.parametrize(
    ("folder", "mode"), [("pi-tools", 0), ("extensions", 0o400), ("renamed", 0)]
)
def test_pi_tools_permission_failure_names_directory(
    hosts: Hosts, tmp_path: Path, folder: str, mode: int
) -> None:
    root = tmp_path / ("renamed" if folder == "renamed" else "pi-tools")
    extensions = root / "extensions"
    extensions.mkdir(parents=True)
    manifest = {"name": "@punt-labs/pi-tools", "pi": {"extensions": ["extensions"]}}
    (root / "package.json").write_text(json.dumps(manifest))
    (extensions / "every.ts").touch()
    hosts.installed["pi"] = str(root)
    blocked = extensions if folder == "extensions" else root
    blocked.chmod(mode)
    try:
        if os.access(blocked, os.X_OK):
            pytest.skip("process can traverse mode-restricted directories")
        with pytest.raises(RuntimeError, match=root.name):
            installer("pi").install()
        assert not hosts.mutations
    finally:
        blocked.chmod(0o700)


@pytest.mark.parametrize("dangling_first", [True, False])
def test_pi_tools_dangling_utility_is_order_independent(
    hosts: Hosts,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    dangling_first: bool,
) -> None:
    root = tmp_path / "pi-tools"
    directory = root / "extensions"
    directory.mkdir(parents=True)
    manifest = {"name": "@punt-labs/pi-tools", "pi": {"extensions": ["extensions"]}}
    (root / "package.json").write_text(json.dumps(manifest))
    utility = directory / "every.ts"
    utility.touch()
    link = directory / "old.ts"
    link.symlink_to(directory / "missing")
    hosts.installed["pi"] = str(root)
    original = Path.iterdir

    def ordered(path: Path) -> Iterator[Path]:
        if path != directory:
            return original(path)
        return iter((link, utility) if dangling_first else (utility, link))

    monkeypatch.setattr(Path, "iterdir", ordered)
    assert not installer("pi").preflight(automatic=True)
    link = link.rename(directory / "biff-bridge.ts")
    assert "biff-bridge" in installer("pi").preflight(automatic=True)
    assert not hosts.mutations


@pytest.mark.parametrize("authority", ["localhost", "LOCALHOST", "LocalHost"])
def test_local_pi_uri_checks_the_resolved_bridge(
    hosts: Hosts, tmp_path: Path, authority: str
) -> None:
    root = tmp_path / "agent tools"
    directory = root / "extensions"
    directory.mkdir(parents=True)
    manifest = {"name": "@punt-labs/pi-tools", "pi": {"extensions": ["extensions"]}}
    (root / "package.json").write_text(json.dumps(manifest))
    (directory / "biff-bridge.ts").touch()
    hosts.installed["pi"] = root.as_uri().replace("file://", f"file://{authority}")
    with pytest.raises(RuntimeError, match="biff-bridge"):
        installer("pi").install()
    assert not hosts.mutations


def test_invalid_pi_package_uri_is_actionable(hosts: Hosts) -> None:
    hosts.installed["pi"] = "file://remote-host/other"
    with pytest.raises(RuntimeError, match="file URI"):
        installer("pi").install()
    assert not hosts.mutations


def test_pi_bridge_symlink_after_verification(hosts: Hosts, tmp_path: Path) -> None:
    link = tmp_path / ".pi/agent/extensions/biff-bridge.ts"
    link.parent.mkdir(parents=True)
    link.symlink_to(tmp_path / "pi-tools/extensions/biff-bridge.ts")
    hosts.fail = "pi install"
    with pytest.raises(RuntimeError, match="offline"):
        installer("pi").install()
    assert link.is_symlink()
    hosts.fail = ""
    installer("pi").install()
    assert not link.is_symlink()
    installer("pi").remove()
    assert link.is_symlink()
