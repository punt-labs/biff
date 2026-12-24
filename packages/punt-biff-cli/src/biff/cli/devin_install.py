"""Verify the selected Devin destination before invoking its native manager."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import ClassVar

import typer

from biff.cli.harness_receipt import HarnessReceipt


@dataclass(frozen=True, slots=True)
class DevinRegistration:
    """Keep the host's scope in the receipt as well as the install command."""

    SOURCE: ClassVar[str] = "punt-labs/biff#plugins/devin"
    _INACTIVE: ClassVar[re.Pattern[str]] = re.compile(r"(?i)\b(disabled|inactive)\b")
    target: str
    installed_local: bool = False

    @classmethod
    def select(cls, scope: str) -> str:
        """Return the receipt value for an explicitly authorized scope."""
        if scope == "local":
            return cls.SOURCE
        if scope == "cloud":
            return f"cloud:{cls.SOURCE}"
        raise ValueError("Expected local or cloud for --devin-scope")

    @classmethod
    def resolve(cls, scope: str | None, hosts: tuple[str, ...]) -> str:
        """Read the receipt only for a managed Devin check or removal."""
        if scope is not None:
            return cls.select(scope)
        if "devin" not in hosts:
            return cls.SOURCE
        target = HarnessReceipt("devin").owned()
        if target and target not in (cls.SOURCE, cls.select("cloud")):
            raise RuntimeError("Devin: invalid receipt target")
        return target or cls.SOURCE

    def flag(self) -> str:
        """Return a native flag; never use an implicit personal scope."""
        return "--cloud" if self.target == self.select("cloud") else "--local"

    def inventory(self, run: Callable[..., str]) -> str:
        """Check sign-in, manager support, scope, policy and source independently."""
        if not re.search(r"(?im)^logged in\b", run("auth", "status")):
            raise PermissionError("Devin unauthenticated: run devin auth login")
        if self.flag() == "--cloud":
            self._check_cloud(run)
        line = self.entry(run("plugins", "list"))
        if line:
            self.verify(line)
        return line

    @classmethod
    def entry(cls, inventory: str) -> str:
        """Decline changes before a version-only manager can lose provenance."""
        line = HarnessReceipt.devin_entry(inventory, cls.SOURCE)
        if cls.version_only(inventory, line):
            raise PermissionError(
                "Devin: plugin list omits sources. Run devin update, then retry."
            )
        return line

    @staticmethod
    def version_only(inventory: str, line: str) -> bool:
        """Recognize the legacy manager's source-free display."""
        row = re.compile(r"\s*•\s+\S+\s+(?:unversioned|v?\d[\w.-]*)\s*")
        if line:
            return bool(row.fullmatch(line))
        heading, _, body = inventory.strip().partition("\n")
        if heading.strip().lower() != "installed plugins":
            return False
        return all(row.fullmatch(item) for item in body.splitlines() if item.strip())

    def current(self, run: Callable[..., str], *, preview: bool) -> str:
        """Report inactive registrations in previews and reject them on install."""
        line = self.inventory(run)
        if preview:
            self._describe(line)
        elif self._INACTIVE.search(line):
            raise PermissionError("Devin: Biff plugin is disabled or inactive")
        return self.target if line else ""

    @staticmethod
    def _check_cloud(run: Callable[..., str]) -> None:
        help_text = run("plugins", "install", "--help")
        if "--cloud" not in help_text.split():
            raise PermissionError("Devin: blocked; manager lacks explicit cloud scope")

    def verify(self, line: str) -> None:
        """Require the selected scope and protect local checkouts."""
        if re.search(r"(?i)blocked|forbidden|managed|personal|org\b", line):
            raise PermissionError("Devin: blocked or managed Biff plugin")
        if re.match(r"^\s*biff\s+\S+\s+/", line):
            raise PermissionError(
                "Devin: preserved local checkout; run devin plugins info biff"
            )
        self._verify_source(line)

    def _verify_source(self, line: str) -> None:
        scopes = re.findall(r"(?i)\b(local|cloud)\b", line.lower())
        if not scopes and self.target == self.SOURCE:
            self._verify_unscoped(line)
            return
        if scopes != [self.flag().removeprefix("--")]:
            raise RuntimeError(f"Devin: cannot confirm {self.flag()[2:]} Biff scope")
        if self.SOURCE not in line.split():
            raise RuntimeError("Devin: cannot confirm Biff source")

    def _verify_unscoped(self, line: str) -> None:
        """Accept Devin's normalized URL only after our own local registration."""
        source = re.escape(f"https://github.com/{self.SOURCE}")
        if not re.fullmatch(
            rf"\s*biff\s+(?:unversioned|v?\d[\w.-]*)\s+{source}\s*", line
        ):
            raise RuntimeError("Devin: cannot confirm local Biff scope")
        if not self.installed_local and HarnessReceipt("devin").owned() != self.target:
            raise PermissionError("Devin: local scope unverified; Biff stays unmanaged")

    def _describe(self, line: str) -> None:
        installed = str(bool(line)).lower()
        active = "unknown"
        if not line or self._INACTIVE.search(line):
            active = "false"
        elif re.search(r"(?i)\bactive\b", line):
            active = "true"
        typer.echo(
            f"devin: present=true installable=true installed={installed} "
            f"active={active} authenticated=true"
        )
