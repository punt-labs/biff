"""Strict package managers and their persistent native registration stores."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

from biff.wire.process_run import ProcessRun

ROOT = Path(__file__).resolve().parents[2]
MARKET = "https://github.com/punt-labs/claude-plugins.git"
CLAUDE = "biff@punt-labs"
DEVIN = "punt-labs/biff#plugins/devin"
HOSTS = ("claude", "devin", "opencode", "pi")
REGISTRY = ".claude/plugins/installed_plugins.json"


class Entry(TypedDict):
    package: str
    scope: str
    version: str
    channel: str
    components: list[str]


class Registration(TypedDict):
    source: str
    scope: str
    version: str
    enabled: bool


@dataclass(frozen=True)
class Catalog:
    home: Path
    release: str
    claude: str
    destination: str

    def store(self, host: str) -> Path:
        return self.home / f".native/{host}.json"

    def rows(self, host: str) -> list[Registration]:
        path = self.store(host)
        rows: list[Registration] = json.loads(path.read_text()) if path.exists() else []
        return rows

    def source(self, host: str) -> str:
        return {
            "claude": CLAUDE,
            "devin": DEVIN,
            "opencode": f"@punt-labs/biff-opencode@{self.release}",
            "pi": f"npm:@punt-labs/biff-pi@{self.release}",
        }[host]

    def scope(self, host: str) -> str:
        return {
            "claude": "user",
            "opencode": "user",
            "pi": "global",
            "devin": self.destination,
        }[host]

    def package(self, host: str) -> Path:
        base = ".pi/agent/npm" if host == "pi" else ".config/opencode"
        return self.home / base / "node_modules/@punt-labs" / f"biff-{host}"

    def register(self, host: str, *, enabled: bool = True) -> None:
        path = self.store(host)
        version = self.claude if host == "claude" else self.release
        row = Registration(
            source=self.source(host),
            scope=self.scope(host),
            version=version,
            enabled=enabled,
        )
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps([*self.rows(host), row]))
        if host in ("pi", "opencode"):
            source = ROOT / "plugins" / host
            package = self.package(host)
            package.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / "package.json", package / "package.json")
            if host == "pi":
                shutil.copyfile(source / "index.ts", package / "index.ts")
            else:
                shutil.copytree(source / "src", package / "src", dirs_exist_ok=True)
        if host == "claude":
            registry = self.home / REGISTRY
            registry.parent.mkdir(parents=True, exist_ok=True)
            registry.write_text(
                json.dumps({"plugins": {CLAUDE: [{"version": version}]}})
            )

    def change(self, host: str, args: list[str]) -> None:
        pin = self.source(host)
        flag = f"--{self.destination}"
        add = {
            "claude": ["plugin", "install", pin, "--scope", "user"],
            "devin": ["plugins", "install", pin, flag, "--yes"],
            "opencode": ["plugin", "add", pin],
            "pi": ["install", pin, "--no-approve"],
        }
        remove = {
            "claude": ["plugin", "uninstall", pin, "--scope", "user", "--keep-data"],
            "devin": ["plugins", "remove", "biff", flag],
            "opencode": ["plugin", "remove", pin],
            "pi": ["remove", pin, "--no-approve"],
        }
        if args == add[host]:
            self.register(host)
        elif args == remove[host]:
            self.store(host).unlink()
            if host == "claude":
                (self.home / REGISTRY).unlink()
                (self.home / REGISTRY).parent.rmdir()
            if host in ("pi", "opencode"):
                shutil.rmtree(self.package(host))
                for folder in self.package(host).parents[: 3 if host == "pi" else 2]:
                    folder.rmdir()
        else:
            raise ValueError("unsupported native operation, scope or source")

    @property
    def market(self) -> Path:
        return self.home / ".native/market"

    def marketplace(self, args: list[str]) -> None:
        if args == ["remove", "punt-labs"]:
            self.market.unlink()
            return
        if args != ["add", MARKET]:
            raise ValueError("unexpected marketplace")
        result = (
            ProcessRun(
                ("git", "ls-remote", "--get-url", args[1]), cwd=self.home, timeout=3
            )
            .require_text()
            .strip()
        )
        if result != MARKET:
            raise ValueError("rewritten marketplace")
        self.market.parent.mkdir(exist_ok=True)
        self.market.write_text(result)

    def components(self, host: str) -> list[str]:
        if host == "claude":
            return ["plugin"] if self.market.read_text() == MARKET else []
        if host == "devin":
            return ["plugin"]
        folder = self.package(host)
        data = json.loads((folder / "package.json").read_text())
        if data["version"] != self.release or data["name"] != f"@punt-labs/biff-{host}":
            raise ValueError("incorrect npm release")
        if host == "pi":
            paths: list[str] = data["pi"]["extensions"]
            return ["extension"] if any((folder / p).is_file() for p in paths) else []
        return [
            name
            for key, name in ((".", "server"), ("./tui", "tui"))
            if (folder / data["exports"].get(key, "")).is_file()
        ]

    def inventory(self) -> dict[str, Entry]:
        inventory: dict[str, Entry] = {}
        for host in HOSTS:
            rows = self.rows(host)
            if len(rows) > 1:
                raise ValueError("multiple registrations")
            if not rows:
                continue
            row = rows[0]
            version = self.claude if host == "claude" else self.release
            if row["source"] != self.source(host) or row["version"] != version:
                raise ValueError("unknown native release")
            package, channel = {
                "claude": (CLAUDE, "https-marketplace"),
                "devin": ("biff", "devin-plugin"),
                "opencode": ("@fixture/biff-v2", "npm"),
                "pi": ("@fixture/biff-pi", "pi-package"),
            }[host]
            inventory[host] = Entry(
                package=package,
                scope=row["scope"],
                version="2.3.4",
                channel=channel,
                components=self.components(host),
            )
        return inventory
