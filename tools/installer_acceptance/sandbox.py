"""Prepare one disposable Git checkout, policy and wheel-backed PATH."""

from __future__ import annotations

import json
import shutil
import stat
import sys
from dataclasses import dataclass, field
from importlib.metadata import version
from pathlib import Path
from subprocess import CompletedProcess

from biff.wire.process_run import ProcessRun
from tools.installer_acceptance.audit import Audit, tracer
from tools.installer_acceptance.native import HOSTS, ROOT, Catalog
from tools.installer_acceptance.proxy import PROFILE, validate


@dataclass(frozen=True)
class Case:
    argv: list[str]
    env: dict[str, str] = field(default_factory=dict[str, str])
    stdin: bool = False
    path: tuple[str, ...] = HOSTS
    config: tuple[str, ...] = ()
    hosts: dict[str, str] = field(default_factory=dict[str, str])
    override: dict[str, str] = field(default_factory=dict[str, str])
    scope: dict[str, str] = field(default_factory=dict[str, str])
    excluded: tuple[str, ...] = ()
    next_argv: list[str] | None = None
    repeat: int = 0
    direct: tuple[str, ...] = ("devin", "opencode")
    minimum: str | dict[str, str] = "0.7.0"
    proxy_version: str | None = "0.7.0"
    schema: int | str = 1
    capabilities: tuple[str, ...] = (
        "challenge-response",
        "websocket",
        "http",
        "claude",
    )
    offline: bool = False
    fault: str = ""

    def policy(self) -> str:
        return json.dumps(
            {
                "direct": self.direct,
                "minimum": self.minimum,
                "schema": self.schema,
                "capabilities": self.capabilities,
                "offline": self.offline,
                "devin_cloud": self.scope.get("devin") == "cloud",
            }
        )


def executable(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise FileNotFoundError(name)
    return path


class Sandbox:
    def __init__(self, root: Path, case: Case) -> None:
        self.root = root
        self.case = case
        self.home = root / "home"
        self.repo = root / "repo"
        self.bin = root / "bin"
        self.catalog = Catalog(
            self.home,
            version("punt-biff"),
            version("punt-biff-claude-code"),
            case.scope.get("devin", "local"),
        )
        self.audit = Audit()
        self.env = {
            "HOME": str(self.home),
            "PATH": str(self.bin),
            "TMPDIR": str(root / "temp"),
            "XDG_RUNTIME_DIR": str(root / "runtime"),
            "PYTHONPATH": str(root / "private"),
            "PUNT_TELEMETRY": "off",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_ALLOW_PROTOCOL": "file",
            "PYTHONDONTWRITEBYTECODE": "1",
            "UV_OFFLINE": "1",
            "NO_COLOR": "1",
            "COLUMNS": "180",
        }

    def stub(self, path: Path, state: str) -> None:
        path.write_text(
            f"#!{sys.executable} -B\nimport sys\nsys.path.insert(0,{str(ROOT)!r})\n"
            "from tools.installer_acceptance.manager import main\n"
            f"main({state!r},{self.catalog.destination!r})\n"
        )
        path.chmod(0o700)

    def prepare_paths(self) -> None:
        for name in ("home", "repo", "bin", "override", "temp", "runtime"):
            (self.root / name).mkdir(mode=0o700)
        for name in (
            "git",
            "sh",
            "cat",
            "grep",
            "mkdir",
            "chmod",
            "tail",
            "mktemp",
            "rm",
            "dirname",
            "sed",
            "awk",
            "tr",
            "head",
            "env",
            "cut",
            "sort",
            "uname",
        ):
            (self.bin / name).symlink_to(executable(name))
        (self.bin / "python3").symlink_to(sys.executable)

    def core_healthy(self, output: str) -> bool:
        """Check the offline doctor's relay and service results and actual home."""
        lines = [line.strip() for line in output.splitlines()]
        data = self.home / ".punt-labs/biff"
        required = ("", "active", "current", "logs", "sessions", "unread")
        return (
            "All required checks passed." in lines
            and any(
                line.startswith("✓ Relay: local filesystem relay") for line in lines
            )
            and any(
                line.startswith("✓ biffd unit: no service manager here")
                for line in lines
            )
            and not (self.home / ".punt-labs").is_symlink()
            and all(
                path.is_dir() and path.lstat().st_mode == stat.S_IFDIR | 0o700
                for path in (data / name for name in required)
            )
        )

    def prepare(self) -> None:
        self.prepare_paths()
        installed = Path(sys.executable).parent
        (self.bin / "biff").symlink_to(installed / "biff")
        # Doctor may try to start the detached daemon. Never launch a listener.
        daemon = self.home / ".local/bin/biffd"
        daemon.parent.mkdir(parents=True, mode=0o700)
        daemon.write_text(f"#!{sys.executable} -B\nraise SystemExit(78)\n")
        daemon.chmod(0o700)
        cli = self.root / "private/biff/cli"
        (source,) = (installed.parent / "lib").glob("python*/site-packages/biff/cli")
        shutil.copytree(source, cli)
        (cli / "bridge_policy.json").write_text(self.case.policy())
        self.stub(self.bin / "uv", "")
        if self.case.proxy_version is not None:
            self.stub(self.bin / "mcp-proxy", self.case.proxy_version)
        self.hosts()
        self.seed()
        self.run(["git", "init", "-q"]).check_returncode()
        if self.case.excluded:
            selected = [n for n in HOSTS if n not in self.case.excluded]
            self.install(
                ["--plugins", ",".join(selected) or "none"], {}
            ).check_returncode()
        if self.case.fault:
            self.upgrade()

    def hosts(self) -> None:
        for host in HOSTS:
            state = self.case.hosts.get(host, "verified")
            if host in self.case.path:
                self.stub(self.bin / host, state)
            if host in self.case.override:
                override = self.root / "override" / host
                self.stub(override, self.case.override[host])
                self.env[f"BIFF_{host.upper()}_BIN"] = str(override)
            if state == "installed-disabled":
                self.catalog.register(host, enabled=False)

    def seed(self) -> None:
        for path in (
            ".punt-labs",
            ".punt-labs/mcp-proxy",
            ".claude",
            ".pi/agent",
            ".config/opencode",
            ".devin",
            ".native",
        ):
            (self.home / path).mkdir(mode=0o700, parents=True, exist_ok=True)
        for host in HOSTS:
            if host in self.case.config:
                (self.home / f".{host}").mkdir(exist_ok=True)
        for name, content in {
            ".claude/settings.json": json.dumps(
                {
                    "statusLine": {"type": "command", "command": "custom"},
                    "theme": "dark",
                }
            ),
            ".pi/agent/settings.json": '{"theme":"dark"}',
            ".devin/settings.json": '{"theme":"dark"}',
            ".config/opencode/opencode.json": '{"theme":"dark"}',
            ".punt-labs/mcp-proxy/other.toml": "[other]\nversion = 1\n",
            ".punt-labs/mcp-proxy/consumers": "other\n",
        }.items():
            (self.home / name).write_text(content)

    def upgrade(self) -> None:
        self.run(["biff", "install", "--plugins", "none"]).check_returncode()
        self.run(["biff", "proxy-profile", "install"]).check_returncode()
        profile = self.home / PROFILE
        profile.write_bytes(profile.read_bytes() + b"# older owned instance\n")
        validate(profile)
        self.run(["biff", "proxy-profile", "check"]).check_returncode()
        self.run(["biff", "doctor"]).check_returncode()
        (self.root / "prior").write_bytes(profile.read_bytes())
        if (
            self.case.fault == "second-session-misattributed"
            and "devin" in self.case.argv
        ):
            devin = profile.with_name("devin.toml")
            shutil.copyfile(self.root / "private/biff/cli/devin.toml", devin)
            devin.chmod(0o644)
            (self.root / "devin-before").write_text(
                str(stat.S_IMODE(devin.stat().st_mode))
            )
        (self.root / "fault").write_text(self.case.fault)

    def run(
        self, argv: list[str], stdin: str = "", env: dict[str, str] | None = None
    ) -> CompletedProcess[str]:
        trace = self.root / "trace"
        cmd = [*tracer(trace), *argv]
        result = ProcessRun(
            cmd, env=self.env | (env or {}), cwd=self.repo, timeout=45, stdin=stdin
        ).capture_merged_text()
        if not trace.exists() or not trace.stat().st_size or "strace:" in result.stdout:
            raise RuntimeError("failed to trace installer")
        return result

    def install(self, argv: list[str], env: dict[str, str]) -> CompletedProcess[str]:
        if env.keys() - {"BIFF_NO_PLUGIN", "BIFF_PLUGINS"}:
            raise ValueError("unsupported installer environment")
        script = ROOT / "install.sh"
        if self.case.stdin:
            return self.run(["sh", "-s", "--", *argv], script.read_text(), env)
        return self.run(["sh", str(script), *argv], env=env)
