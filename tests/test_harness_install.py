"""Exercise native adapters without contacting registries or touching user homes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from biff.cli.harness_install import HarnessInstall
from biff.wire.process_run import ProcessRun

HOSTS = ("claude", "devin", "pi", "opencode")
URL = "https://github.com/punt-labs/claude-plugins.git"
PI = "npm:@punt-labs/biff-pi@1.2.3"
OC = "@punt-labs/biff-opencode@1.2.3"


def installer(*names: str) -> HarnessInstall:
    return HarnessInstall(names, version="1.2.3", claude_version="4.5.6")


class Hosts:
    def __init__(self) -> None:
        self.installed: dict[str, str] = {}
        self.market = False
        self.auth = "Logged in as tester"
        self.mutations: list[str] = []
        self.fail = ""
        self.scope = "user"

    def run(self, argv: tuple[str, ...]) -> str:
        host = argv[0]
        cmd = " ".join(argv)
        value = self.installed.get(host, "")
        if cmd == "devin auth status":
            return self.auth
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
            return f"User packages:\n  {value}"
        return self.mutate(argv)

    def mutate(self, argv: tuple[str, ...]) -> str:
        host = argv[0]
        cmd = " ".join(argv)
        self.mutations.append(cmd)
        if "marketplace" in cmd:
            self.market = "add" in argv
        elif "remove" in argv or "uninstall" in argv:
            del self.installed[host]
        elif host == "claude":
            self.installed[host] = "4.5.6"
        elif host == "devin":
            self.installed[host] = "biff (local)"
        else:
            self.installed[host] = next(arg for arg in argv if "@punt-labs/" in arg)
        if self.fail and self.fail in cmd:
            raise RuntimeError("offline")
        return ""


@pytest.fixture
def hosts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Hosts:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.delenv("PI_CODING_AGENT_DIR", raising=False)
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
    assert "devin plugins install punt-labs/biff#devin-plugin --local --yes" in (
        hosts.mutations
    )
    assert f"pi install {PI} --no-approve" in hosts.mutations
    assert f"opencode plugin add {OC}" in hosts.mutations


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
    hosts.installed["pi"] = PI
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
