"""Check native package identity and install the pinned OpenCode release."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from hashlib import file_digest, sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import ClassVar, Literal, Self, final
from urllib.parse import urlencode
from zipfile import BadZipFile, ZipFile

from pydantic import BaseModel, ConfigDict, JsonValue, TypeAdapter

from biff.wire.process_run import ProcessRun

__all__ = ["NativePackage"]


@final
@dataclass(frozen=True, slots=True)
class NativePackage:
    """Activate a verified package through OpenCode's global discovery directory."""

    class UserInstallationError(RuntimeError):
        """Leave an externally managed registration intact during discovery."""

    PIN: ClassVar[Path] = Path(__file__).with_name("opencode.json")
    RELEASE: ClassVar[str] = r"\d+\.\d+\.\d+(?:[-+][\w.-]+)?-[a-f0-9]{64}"
    LEGACY: ClassVar[str] = "punt-biff"
    LAST_LEGACY: ClassVar[tuple[int, ...]] = (1, 32, 0)
    version: str
    digest: str
    tree: str
    plugins: Path
    store: Path

    @staticmethod
    def session_report(executable: str) -> str:
        """Report runtime status separately from package verification."""
        return _OpenCodeDoctor(executable).report()

    @staticmethod
    def metadata(path: Path) -> dict[str, JsonValue]:
        """Read an optional package or host settings file."""
        try:
            return TypeAdapter(dict[str, JsonValue]).validate_json(path.read_bytes())
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            raise RuntimeError("Cannot verify local plugin metadata") from None

    @staticmethod
    def name(source: str) -> str:
        """Identify a local package from an absolute path or a file URL."""
        if not source.startswith(("/", "file:/")):
            return ""
        try:
            path = Path.from_uri(source) if source.startswith("file:") else Path(source)
            path = path.resolve()
            candidates = path.parents if path.is_file() else (path,)
            for root in candidates:
                manifest = root / "package.json"
                if manifest.is_file():
                    return str(NativePackage.metadata(manifest).get("name", ""))
        except (OSError, ValueError):
            raise RuntimeError("Cannot verify local plugin package metadata") from None
        return ""

    @classmethod
    def opencode_pin(cls, configured: str, listed: str, target: str) -> str:
        """Reconcile native configuration with the loaded or installed package."""
        if not listed and configured == target and cls.opencode_installed(configured):
            return configured
        if configured not in ("", listed):
            raise cls.UserInstallationError(
                "opencode: preserve user installation; inventory differs"
            )
        return listed

    @classmethod
    def opencode_installed(cls, target: str) -> bool:
        """Check files when a new standalone server has not loaded its plugins yet."""
        cache = Path(os.getenv("XDG_CACHE_HOME") or Path.home() / ".cache")
        versions = cache / "opencode/npm" / target
        name, version = target.rsplit("@", 1)
        return any(
            cls._complete(directory / "node_modules" / name, name, version)
            for directory in versions.glob("*")
            if directory.name.isdecimal() and not directory.is_symlink()
        )

    @classmethod
    def _complete(cls, root: Path, name: str, version: str) -> bool:
        """Check package identity and all required OpenCode exports."""
        package = cls.metadata(root / "package.json")
        if package.get("name") != name or package.get("version") != version:
            return False
        exports = package.get("exports")
        return isinstance(exports, dict) and all(
            cls._entry(root, exports.get(key)) for key in (".", "./tui", "./rpc")
        )

    @staticmethod
    def _entry(root: Path, entry: JsonValue) -> bool:
        if not isinstance(entry, str) or not entry.startswith("./"):
            return False
        path = (root / entry).resolve()
        return path.is_relative_to(root.resolve()) and path.is_file()

    @staticmethod
    def _check_legacy(mcp: JsonValue) -> None:
        servers = mcp.get("servers", mcp) if isinstance(mcp, dict) else None
        entry = servers.get("biff") if isinstance(servers, dict) else None
        if isinstance(entry, dict) and not entry.get("disabled"):
            raise NativePackage.UserInstallationError(
                "OpenCode: preserved legacy fixed-user mcp.biff server"
            )

    @staticmethod
    def _specs(plugins: JsonValue) -> list[str]:
        specs: list[str] = []
        if isinstance(plugins, list):
            for item in plugins:
                spec = item[0] if isinstance(item, list) and item else item
                if isinstance(spec, str):
                    specs.append(spec)
        return specs

    @classmethod
    def configured(cls, raw: str, *, preflight: bool) -> str:
        """Read the host's merged configuration without logging private data."""
        # The host normalizes both JSONC and JSON to the V2 servers table.
        try:
            sources = TypeAdapter(list[dict[str, JsonValue]]).validate_json(raw)
        except ValueError:
            # Validation errors contain excerpts of the host's private config.
            raise RuntimeError("Invalid OpenCode configuration") from None
        configured: list[str] = []
        for source in sources:
            info = source.get("info")
            if not isinstance(info, dict):
                continue
            configured.extend(cls._specs(info.get("plugins")))
            if preflight:
                cls._check_legacy(info.get("mcp"))
        return "\n".join(configured)

    @classmethod
    def release(cls, version: str) -> Self | None:
        """Read the release pin; development wheels use the local npm fixture."""
        if not cls.PIN.exists():
            return None
        pin = NativePackage.metadata(cls.PIN)
        if pin.get("version") != version:
            msg = "OpenCode release pin does not match this CLI"
            raise RuntimeError(msg)
        home = Path.home()
        base = Path(os.getenv("XDG_CONFIG_HOME") or home / ".config")
        config = Path(os.getenv("OPENCODE_CONFIG_DIR") or base / "opencode")
        if not config.is_absolute():
            msg = "OpenCode configuration directory must be absolute"
            raise RuntimeError(msg)
        return cls(
            version,
            cls._digest(pin.get("sha256")),
            cls._digest(pin.get("tree")),
            config / "plugins",
            home / ".local/share/punt-labs/biff-opencode",
        )

    @staticmethod
    def _digest(value: JsonValue) -> str:
        if not isinstance(value, str) or not re.fullmatch("[a-f0-9]{64}", value):
            msg = "Invalid OpenCode release digest"
            raise RuntimeError(msg)
        return value

    @property
    def target(self) -> str:
        """Return the exact activation target stored in the installation receipt."""
        return str(self.store / f"github-{self.version}-{self.tree}")

    def _managed(self, path: Path) -> bool:
        return path.parent == self.store and bool(
            re.fullmatch(f"github-{self.RELEASE}", path.name)
        )

    def _link(self, target: Path) -> Path:
        """Name each release's link: OpenCode unloads a link that is retargeted."""
        release = target.name.removeprefix("github-")
        version = tuple(int(part) for part in re.findall(r"\d+", release)[:3])
        # Releases up to LAST_LEGACY can find only the legacy name.
        if version <= self.LAST_LEGACY:
            return self.plugins / self.LEGACY
        return self.plugins / f"{self.LEGACY}-{release}"

    def _links(self) -> list[Path]:
        """List this installer's links, and leave similar names alone."""
        if not self.plugins.is_dir():
            return []
        names = re.compile(f"{self.LEGACY}(-{self.RELEASE})?")
        found = sorted(p for p in self.plugins.iterdir() if names.fullmatch(p.name))
        for link in found:
            self._require_owned(link)
        return found

    def _require_owned(self, link: Path) -> None:
        if not link.is_symlink() or not self._managed(link.readlink()):
            msg = f"OpenCode: preserve user installation at {link}"
            raise self.UserInstallationError(msg)

    def _check_directories(self) -> None:
        for directory in (self.plugins, self.store):
            if directory.is_symlink():
                msg = f"OpenCode: unsafe directory {directory}"
                raise RuntimeError(msg)

    def current(self, inventory: str, owned: str, *, verify: bool) -> str:
        """Reject unmanaged or incomplete installations without editing JSONC.

        An interrupted upgrade, or an older installer run over a newer release,
        leaves two links. The receipt's target then says which one is installed.
        """
        self._check_directories()
        links = self._links()
        if not links:
            return ""
        link = next((p for p in links if str(p.readlink()) == owned), links[0])
        path = link.readlink()
        if verify:
            self._require_discovered(inventory, link)
            self._verify(path)
            self._integrity(path)
        return str(path)

    @staticmethod
    def _require_discovered(inventory: str, link: Path) -> None:
        if not any(row.rstrip().endswith(str(link)) for row in inventory.splitlines()):
            msg = f"OpenCode did not discover {link}"
            raise RuntimeError(msg)

    def _verify(self, path: Path) -> None:
        version = path.name.removeprefix("github-").rsplit("-", 1)[0]
        if path.is_symlink() or not self._complete(
            path, "@punt-labs/biff-opencode", version
        ):
            msg = f"Incomplete OpenCode release package at {path}"
            raise RuntimeError(msg)

    @staticmethod
    def _integrity(path: Path) -> None:
        tree = sha256()
        for entry in sorted(path.rglob("*")):
            if entry.is_symlink():
                msg = "OpenCode integrity check refused a symbolic link"
                raise RuntimeError(msg)
            if not entry.is_dir():
                name = entry.relative_to(path).as_posix()
                with entry.open("rb") as stream:
                    data = file_digest(stream, "sha256").digest()
                tree.update(name.encode() + b"\0" + data)
        if not path.name.endswith("-" + tree.hexdigest()):
            msg = f"OpenCode cache integrity check failed: {path}"
            raise RuntimeError(msg)

    def _fetch(self, archive: Path) -> None:
        name = f"biff-opencode-{self.version}.zip"
        base = "https://github.com/punt-labs/biff/releases/download"
        url = f"{base}/v{self.version}/{name}"
        command = (
            "curl",
            "--disable",
            "-fsSL",
            "--proto",
            "=https",
            "--connect-timeout",
            "15",
            "--retry",
            "2",
            "--retry-max-time",
            "45",
            "--max-time",
            "300",
            "--max-filesize",
            "67108864",
            "--output",
            str(archive),
            url,
        )
        try:
            ProcessRun(command, timeout=360, stdin="").require_text()
        except (OSError, subprocess.SubprocessError) as exc:
            msg = f"OpenCode: could not download {url}"
            raise RuntimeError(msg) from exc
        with archive.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != self.digest:
                msg = "OpenCode release SHA256 mismatch; discarded download"
                raise RuntimeError(msg)

    def _unpack(self, target: Path) -> None:
        self.store.mkdir(mode=0o700, parents=True, exist_ok=True)
        with TemporaryDirectory(dir=self.store) as folder:
            archive = Path(folder) / "download.zip"
            self._fetch(archive)
            staged = Path(folder) / target.name
            try:
                with ZipFile(archive) as package:
                    for member in package.infolist():
                        relative = Path(member.filename)
                        if relative.is_absolute() or ".." in relative.parts:
                            msg = "Unsafe OpenCode package path"
                            raise RuntimeError(msg)
                        dest = staged / relative
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        with package.open(member) as src, dest.open("xb") as out:
                            shutil.copyfileobj(src, out)
            except BadZipFile as exc:
                msg = "Invalid OpenCode release archive"
                raise RuntimeError(msg) from exc
            self._verify(staged)
            self._integrity(staged)
            staged.rename(target)

    def _ensure_release(self, path: Path) -> None:
        if str(path) == self.target and not path.exists():
            self._unpack(path)
        else:
            self._verify(path)
            self._integrity(path)

    def activate(self, target: str) -> None:
        """Replace the discovery link only after the complete package is available."""
        self._check_directories()
        path = Path(target)
        if not self._managed(path):
            msg = "Invalid OpenCode release target"
            raise RuntimeError(msg)
        self._ensure_release(path)
        self.plugins.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Link the new release first: an interruption must not leave no plugin.
        links, new = self._links(), self._link(path)
        if new not in links:
            new.symlink_to(path)
        for link in links:
            if link != new:
                link.unlink()

    def discard(self, target: str) -> None:
        """Remove the owned links, keeping cached releases."""
        if self.current("", target, verify=False) != target:
            msg = "OpenCode registration changed; refusing removal"
            raise RuntimeError(msg)
        for link in self._links():
            link.unlink()


class _SessionState(BaseModel):
    """Only display validated fields; API errors can contain private material."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    bound: bool
    fresh: bool
    wake: bool
    delivery: Literal["push", "stale", "offline"]

    def describe(self) -> str:
        """Separate an active grant from current reachability."""
        binding = "live" if self.bound else "inactive"
        status = "fresh" if self.bound and self.fresh else "unavailable"
        wake = "on" if self.wake else "off"
        return (
            f"binding: {binding}; status: {status}; wake: {wake}; "
            f"delivery: {self.delivery}"
        )


@dataclass(frozen=True, slots=True)
class _OpenCodeDoctor:
    """Probe only the calling OpenCode session, independently of install checks."""

    executable: str

    def report(self) -> str:
        """Do not claim tool delivery from a successful package inspection."""
        session = os.getenv("OPENCODE_SESSION_ID", "")
        if not re.fullmatch(r"ses_[A-Za-z0-9_-]{1,124}", session):
            return (
                "agent tools, binding, status freshness and wake unverified. "
                "Run biff doctor inside an OpenCode session."
            )
        directory = self._directory(session)
        if not directory:
            return (
                "agent tools, binding, status freshness and wake unverified. "
                "Check the current OpenCode session and service."
            )
        query = "?" + urlencode({"location[directory]": directory})
        tools = self._tools(query)
        state = self._session(query, session)
        return f"agent tools: MCP {tools}; {state}"

    def _directory(self, session: str) -> str | None:
        """Use the owning conversation's location even in a subdirectory."""
        data = self._request("get", f"/api/session/{session}").get("data")
        location = data.get("location") if isinstance(data, dict) else None
        directory = location.get("directory") if isinstance(location, dict) else None
        if isinstance(directory, str) and Path(directory).is_absolute():
            return directory
        return None

    def _request(self, *args: str) -> dict[str, JsonValue]:
        try:
            response = ProcessRun(
                (self.executable, "api", *args), timeout=6, cwd=Path.home(), stdin=""
            ).require_text()
            return TypeAdapter(dict[str, JsonValue]).validate_json(response)
        except (OSError, ValueError, subprocess.SubprocessError):
            return {}

    def _tools(self, query: str) -> str:
        data = self._request("get", "/api/mcp" + query).get("data")
        if not isinstance(data, list):
            return "unverified (check opencode mcp list)"
        for item in data:
            if isinstance(item, dict) and item.get("name") == "biff":
                return self._connection(item.get("status"))
        return "unavailable (check opencode mcp list)"

    @staticmethod
    def _connection(status: JsonValue) -> str:
        if isinstance(status, dict) and status.get("status") == "connected":
            return "connected (permissions apply per call)"
        return "unavailable (check opencode mcp list)"

    def _session(self, query: str, session: str) -> str:
        reply = self._request(
            "post",
            "/api/rpc/biff/diagnostic" + query,
            "--data",
            json.dumps({"input": {"sessionID": session}}),
        )
        try:
            return _SessionState.model_validate(reply.get("output")).describe()
        except ValueError:
            return (
                "binding, status freshness and wake unverified. "
                "Check /biff/status, checkout activation and snapshot permissions."
            )
