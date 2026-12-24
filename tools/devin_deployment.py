"""Report local Devin and Biff provenance without starting a session or service."""

from __future__ import annotations

import os
import re
import stat
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from biff.cli.devin_install import DevinRegistration
from biff.cli.devin_upgrade import DevinUpgrade
from biff.wire.identity import owner_name, resolve_mcp_identity
from biff.wire.process_run import ProcessRun
from plugins.devin.scripts.biff_session import (
    RefusedError,
    enabled,
    installed_python,
    private_dir,
    read_private,
)

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins/devin"
UNKNOWN = "unverified"


def query(*args: str, cwd: Path = ROOT) -> str:
    """Keep raw host output, identity details and command errors out of receipts."""
    try:
        return ProcessRun(args, cwd=cwd, stdin="", timeout=15).require_text()
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return ""


def field(text: str, name: str) -> str:
    values = re.findall(rf"(?m)^[ \t]*{name}:?[ \t]+(.+)$", text)
    return values[0].strip() if len(values) == 1 else ""


def revision(path: Path) -> str:
    value = query("git", "rev-parse", "--verify", "HEAD", cwd=path).strip()
    return value if re.fullmatch("[a-f0-9]{40}", value) else UNKNOWN


def matches_tree(source: Path, candidate: Path) -> bool:
    """Compare file sets and bytes, not a manifest version or a worktree name."""
    if candidate.resolve() != candidate or not candidate.is_dir():
        return False
    files = {
        p.relative_to(source)
        for p in source.rglob("*")
        if p.is_file() and "__pycache__" not in p.relative_to(source).parts
    }
    seen: set[Path] = set()
    for path in candidate.rglob("*"):
        if path.is_symlink():
            return False
        if path.is_dir():
            continue
        relative = path.relative_to(candidate)
        if "__pycache__" in relative.parts and path.suffix == ".pyc":
            continue
        if relative not in files or not path.is_file():
            return False
        expected = source / relative
        if expected.is_symlink() or path.stat().st_size != expected.stat().st_size:
            return False
        if bool(path.stat().st_mode & 0o100) != bool(expected.stat().st_mode & 0o100):
            return False
        if path.read_bytes() != expected.read_bytes():
            return False
        seen.add(relative)
    return bool(files) and files == seen


@dataclass(frozen=True)
class Inventory:
    listing: str
    info: str
    server: str

    def rows(self) -> list[str]:
        return re.findall(r"(?im)^[ \t]*(?:\u2022\s*)?biff(?:[ \t].*)?$", self.listing)

    def scope(self) -> str:
        if not self.listing.strip():
            return "unavailable"
        rows = self.rows()
        if not rows:
            return "absent" if "Plugins" in self.listing else UNKNOWN
        if len(rows) != 1:
            return "duplicate"
        row = rows[0]
        if DevinRegistration.version_only(self.listing, row):
            return "source missing"
        policy = f"{row} {field(self.info, 'Status')} {field(self.info, 'Scope')}"
        for flag in ("disabled", "inactive", "blocked", "managed", "personal", "cloud"):
            if re.search(rf"(?i)\b{flag}\b", policy):
                return flag
        if re.fullmatch(r"\s*biff\s+(unversioned|v?\d[\w.-]*)\s+/.+", row):
            return "linked local"
        if DevinRegistration.SOURCE in row.split():
            return "explicit local" if "(local)" in row else "scope unknown"
        if f"https://github.com/{DevinRegistration.SOURCE}" in row.split():
            return "scope unknown"
        return UNKNOWN

    def folder(self) -> Path | None:
        if self.scope() != "linked local":
            return None
        path = self.rows()[0].split(maxsplit=2)[2].strip()
        return Path(path) if path == field(self.info, "Source") else None

    def launcher(self) -> str:
        source = field(self.server, "Source")
        if not source.startswith("plugin "):
            return "override or unavailable"
        folder = self.folder()
        link = source.removeprefix("plugin ")
        if link.startswith("~/"):
            link = str(Path.home() / link[2:])
        if not folder or link != str(folder):
            return "source mismatch"
        command = field(self.server, "Command")
        if command.startswith("sh "):
            return "legacy shell"
        expected_commands = {
            f"python3 -I -S {folder}/scripts/biff_session.py mcp",
            "python3 -I -S ${CLAUDE_PLUGIN_ROOT}/scripts/biff_session.py mcp",
        }
        if command not in expected_commands:
            return "command mismatch"
        start = (
            'python3 -I -S "$DEVIN_PLUGIN_ROOT/scripts/biff_session.py" session-start'
        )
        pattern = rf"(?m)^[ \t]*runs: {re.escape(start)}(?: \(timeout: \d+ms\))?$"
        valid = len(re.findall(pattern, self.info)) == 1
        return "matching" if valid else "hook mismatch"

    def matches(self) -> bool:
        folder = self.folder()
        return bool(
            folder and self.launcher() == "matching" and matches_tree(PLUGIN, folder)
        )


def profile_status() -> str:
    try:
        profile = private_dir(Path.home(), ".punt-labs", "mcp-proxy") / "devin.toml"
        if stat.S_IMODE(profile.lstat().st_mode) != 0o600:
            return "unsafe"
        if read_private(profile) != (PLUGIN / "profile/devin.toml").read_bytes():
            return "owned 0600 different"
        return "owned 0600 matching"
    except FileNotFoundError:
        return "missing"
    except (OSError, RefusedError):
        return "unsafe"


def version(text: str) -> str:
    match = re.match(
        r"(?i)^(?:(?:devin|biff|mcp-proxy) )?v?(\d+\.\d+\.\d+|dev)\b", text
    )
    return match[1] if match else UNKNOWN


def package_source(python: Path) -> str:
    """Compare the complete namespace, including split editable installations."""
    locations = query(
        str(python), "-I", "-B", "-c", r"import biff; print(*biff.__path__, sep='\n')"
    ).splitlines()
    if not locations:
        return UNKNOWN
    sources = [ROOT / "src/biff", *ROOT.glob("packages/punt-biff-*/src/biff")]
    expected = {
        path.relative_to(source): path
        for source in sources
        for path in source.rglob("*.py")
    }
    for installed in dict.fromkeys(map(Path, locations)):
        if not installed.is_absolute() or installed.name != "biff":
            return UNKNOWN
        for path in installed.rglob("*.py"):
            relative = path.relative_to(installed)
            candidate = expected.pop(relative, None)
            if not candidate or not path.is_file() or path.is_symlink():
                return f"different (unexpected source, {revision(installed)})"
            if path.read_bytes() != candidate.read_bytes():
                return f"different ({relative.parts[0]}, {revision(installed)})"
    return "different (missing sources)" if expected else "matching Python sources"


def service(status: str, python: Path) -> str:
    pid = field(status, "pid")
    if not pid.isdecimal() or field(status, "health") != "ok":
        return UNKNOWN
    unit = query(
        "systemctl",
        "--user",
        "show",
        "biffd.service",
        "-p",
        "MainPID",
        "-p",
        "ExecStart",
    )
    path = re.search(r"(?m)^ExecStart=\{ path=([^;]+?) ;", unit)
    if not path or f"MainPID={pid}" not in unit.splitlines():
        return "not matched to user service"
    if Path(path[1]).resolve(strict=True) != python.with_name("biffd").resolve(
        strict=True
    ):
        return "different service executable"
    return "same service executable and PID"


def preview() -> str:
    result = ProcessRun(
        (
            "biff",
            "install",
            "--plugins",
            "devin",
            "--devin-scope",
            "local",
            "--dry-run",
        ),
        timeout=30,
        stdin="",
    ).capture_merged_text()
    if result.returncode and "preserved local checkout" in result.stdout:
        return "preserved local checkout"
    return "preview available" if not result.returncode else UNKNOWN


def inspect(root: Path) -> bool:
    auth = query("devin", "auth", "status")
    signed_in = (
        not DevinUpgrade.signed_out(auth)
        and len(re.findall(r"(?im)^logged in\b", auth)) == 1
    )
    listing = query("devin", "plugins", "list") if signed_in else ""
    info = query("devin", "plugins", "info", "biff") if listing else ""
    server = query("devin", "mcp", "get", "biff", cwd=root) if listing else ""
    inventory = Inventory(listing, info, server)
    folder = inventory.folder()
    matching = inventory.matches()
    profile = profile_status()
    cli = version(query("biff", "--version"))
    proxy = version(query("mcp-proxy", "--version"))
    host = version(query("devin", "--version"))
    status = query("biff", "daemon", "status")
    daemon = version(field(status, "version"))
    linked = revision(folder) if folder else UNKNOWN
    healthy = field(status, "health") == "ok"
    sys.stdout.write(
        f"Candidate: {revision(ROOT)}\n"
        f"Devin CLI: {host}; signed-in inventory: {bool(listing)}\n"
        f"Registration: {inventory.scope()}; revision: {linked}\n"
        f"Effective MCP: {inventory.launcher()}; plugin match: {matching}\n"
        f"Proxy: {proxy}; profile: {profile}\n"
        f"Biff CLI: {cli}; daemon: {daemon}; healthy: {healthy}\n"
    )
    python = installed_python(root)
    source = package_source(python)
    unit = service(status, python)
    dry_run = preview() if listing else UNKNOWN
    sys.stdout.write(f"Biff: {source}; {unit}\nInstaller: {dry_run}\n")
    enabled(root)
    identity = root / ".punt-labs/ethos/identities/devin.yaml"
    agent = (
        identity.is_file()
        and identity.resolve() == identity
        and resolve_mcp_identity(root, "devin")[2] == "agent"
    )
    manager = bool(owner_name(root))
    sys.stdout.write(
        f"Checkout enabled; Devin agent: {agent}; manager configured: {manager}\n"
    )
    return all(
        (
            bool(listing),
            matching,
            profile == "owned 0600 matching",
            cli == daemon != UNKNOWN,
            proxy != UNKNOWN,
            host != UNKNOWN,
            source == "matching Python sources",
            unit == "same service executable and PID",
            dry_run == "preserved local checkout",
            agent,
            manager,
        )
    )


if __name__ == "__main__":
    try:
        ok = inspect(Path(os.environ.get("DEVIN_CHECKOUT", ROOT)).resolve(strict=True))
    except (RefusedError, OSError, ValueError, subprocess.SubprocessError):
        ok = False
    if not ok:
        sys.exit(
            "Unverified. Preserve the installation; see TESTING.md before switching."
        )
    sys.stdout.write(
        "Disk checks passed. Verify fresh /biff:status and /biff:who before use.\n"
    )
