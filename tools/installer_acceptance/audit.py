"""Trace successful filesystem mutations across exec, rollback and recovery."""

import os
import re
import shutil
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from tools.installer_acceptance.native import HOSTS, REGISTRY
from tools.installer_acceptance.proxy import PROFILE

CALLS = (
    "open,openat,openat2,creat,rename,renameat,renameat2,unlink,unlinkat,"
    "link,linkat,symlink,symlinkat,mkdir,mkdirat,rmdir,chmod,fchmod,fchmodat,"
    "truncate,ftruncate,utimensat,chown,fchown,connect,bind,socket"
)


def tracer(trace: Path) -> list[str]:
    binary = shutil.which("strace")
    if not binary:
        raise RuntimeError("Linux strace required for offline installer tests")
    return [
        binary,
        "-f",
        "-q",
        "-y",
        "--seccomp-bpf",
        "--kill-on-exit",
        "-s",
        "4096",
        "-e",
        f"trace={CALLS}",
        "-e",
        "inject=connect,bind,socket:error=ECONNREFUSED",
        "-e",
        "status=successful",
        "-o",
        str(trace),
    ]


def paths(line: str) -> list[str]:
    call, _, result = line.partition(" = ")
    if not result or result.startswith("-"):
        return []
    if re.search(r"\bopen(?:at2?)?\(", call):
        if not re.search(r"O_(WRONLY|RDWR|CREAT|TRUNC)", call):
            return []
        return re.findall(r"<([^>]+)>", result)
    names = re.findall(r'(?:<([^>]+)>, )?"([^"]+)"', call)
    if not names:
        return re.findall(r"<([^>]+)>", call)
    if "link" in call:
        names = names[-1:]
    return [os.path.normpath(Path(base) / name) for base, name in names]


def mutations(root: Path, trace: str) -> Iterator[str]:
    for line in trace.splitlines():
        for name in paths(line):
            path = Path(name)
            if not path.is_absolute():
                path = root / "repo" / path
            if path.is_relative_to(root):
                relative = path.relative_to(root).as_posix()
                if relative.startswith(
                    ("home/", "repo/", "bin/", "private/", "override/")
                ):
                    yield relative


def owner(name: str) -> str:
    relay = "repo/.punt-labs/local/biff"
    if name in {
        "repo/.punt-labs",
        "repo/.punt-labs/local",
        relay,
        relay + "/.gitignore",
        relay + "/relay",
    } or name.startswith(relay + "/relay/.probe-"):
        return "core"
    if name.startswith("home/.native/"):
        return "claude" if name.endswith("/market") else Path(name).stem
    if name == "home/" + REGISTRY or name == "home/.claude/plugins":
        return "claude"
    for host, base in (
        ("pi", "home/.pi/agent/npm"),
        ("opencode", "home/.config/opencode"),
    ):
        modules = base + "/node_modules"
        package = f"{modules}/@punt-labs/biff-{host}"
        if name in {base, modules, modules + "/@punt-labs", package} or name.startswith(
            package + "/"
        ):
            return host
    if name.startswith("home/.punt-labs/mcp-proxy/"):
        return "proxy" if Path(name).name.startswith(("biff.", "tmp")) else "protected"
    return core_owner(name)


def core_owner(name: str) -> str:
    if name.startswith("home/.punt-labs/biff/plugins/"):
        host = Path(name).name.split(".")[0]
        return host if host in HOSTS else "protected"
    if name.startswith("home/.punt-labs/biff/"):
        part = name.split("/", 3)[3]
        if part in {
            "plugins",
            "excluded-plugins",
            "active",
            "current",
            "logs",
            "sessions",
            "unread",
            "run",
        } or part.startswith(("tmp", "install-", ".install")):
            return "core"
    if name in {"home/.punt-labs/biff", "home/.native"}:
        return "core"
    return "protected"


@dataclass
class Audit:
    protected: list[str] = field(default_factory=list[str])
    unexpected: list[str] = field(default_factory=list[str])

    def measure(self, root: Path, trace: str, allowed: set[str]) -> list[str]:
        writes: list[str] = []
        for path in mutations(root, trace):
            if path.startswith("home/.punt-labs/biff/logs/"):
                continue
            writes.append(path)
            host = owner(path)
            if host == "protected":
                self.protected.append(path)
            elif host != "core" and host not in allowed:
                self.unexpected.append(path)
        operations = root / "operations"
        if operations.exists():
            for action in operations.read_text().splitlines():
                writes.append(action)
                if action not in allowed and action != "uv":
                    self.unexpected.append(action)
        self.check_edit(root, trace)
        return writes

    def check_edit(self, root: Path, trace: str) -> None:
        edit = root / "edited"
        if edit.exists():
            profile = "home/" + PROFILE
            _, marker, after = trace.partition(f"<{edit}>")
            if (
                not marker
                or profile in mutations(root, after)
                or not (root / profile).exists()
                or (root / profile).read_bytes() != edit.read_bytes()
            ):
                self.protected.append(profile)
