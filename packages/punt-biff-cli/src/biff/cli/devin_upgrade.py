"""Update Devin registrations without adopting external ones."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from biff.cli.devin_install import DevinRegistration
from biff.cli.harness_receipt import HarnessReceipt
from biff.cli.native_upgrade import NativeUpgrade

DEVIN_CURRENT = "Devin: current (managed by Devin)"


@dataclass(frozen=True, slots=True)
class DevinUpgrade:
    """Run each native action once, checking the resulting inventory each time."""

    run: Callable[..., str]
    request: NativeUpgrade
    release: str

    def apply(self, target: str, owned: str) -> str:
        """Verify the source without assuming ownership of unscoped plugins."""
        if target != DevinRegistration.SOURCE or owned not in ("", target):
            return ""
        account = self._authenticate()
        line = self._registration()
        if not line:
            return ""
        return self._plugin(line, account, owned=bool(owned))

    def _plugin(self, line: str, account: str, *, owned: bool) -> str:
        source = re.escape(DevinRegistration.SOURCE)
        canonical = re.fullmatch(
            rf"\s*biff\s+v?([0-9.]+)\s+https://github.com/{source}\s*", line
        )
        if canonical:
            self._update(account, canonical, unscoped=True)
            return "" if owned else DEVIN_CURRENT
        DevinRegistration(DevinRegistration.SOURCE).verify(line)
        local = re.fullmatch(
            rf"\s*(?:•\s+)?biff\s+\(local\)\s+v?([0-9.]+)\s+{source}(?:\s+active)?\s*",
            line,
        )
        if local:
            self._update(account, local, unscoped=False)
        return ""

    def _authenticate(self) -> str:
        status = self.run("auth", "status")
        if self.signed_out(status):
            raise PermissionError("Devin: unauthenticated; run devin auth login")
        return self._account(status)

    @staticmethod
    def signed_out(status: str) -> bool:
        """Only an explicit negative status means signed out."""
        return bool(
            re.search(r"(?im)^(?:not logged in|signed out|logged out)\b", status)
        )

    @staticmethod
    def _account(status: str) -> str:
        matches: list[str] = re.findall(r"(?im)^logged in\b.*", status)
        if len(matches) != 1:
            raise PermissionError("Devin: cannot confirm sign-in")
        ids = re.findall(r"(?im)^[ \t]*User ID:[ \t]*(\S+)[ \t]*$", status)
        teams = re.findall(r"(?im)^[ \t]*Team ID:[ \t]*(\S+)[ \t]*$", status)
        if len(teams) > 1:
            return ""
        if len(ids) == 1:
            return repr((ids[0], teams))
        if not ids and re.fullmatch(r"(?i)logged in as \S.*", matches[0]):
            return repr((matches[0], teams))
        return ""

    def _check_account(self, account: str) -> None:
        if self._account(self.run("auth", "status")) != account:
            raise PermissionError("Devin: account changed during upgrade")

    def _registration(self) -> str:
        """Leave updating the Devin application itself to the user."""
        inventory = self.run("plugins", "list")
        line = HarnessReceipt.devin_entry(inventory, DevinRegistration.SOURCE)
        if DevinRegistration.version_only(inventory, line):
            raise PermissionError("Devin: plugin list omits sources; run devin update")
        return line

    def _probe(self, account: str) -> str:
        self._check_account(account)
        return DevinRegistration.entry(self.run("plugins", "list"))

    def _update(self, account: str, match: re.Match[str], *, unscoped: bool) -> None:
        current = match.group(1)
        if not self.request.stale(current, self.release):
            return
        if not account:
            raise PermissionError("Devin: cannot verify account for plugin update")
        self._announce(current, unscoped=unscoped)
        if self._probe(account) != match.group():
            raise PermissionError("Devin: Biff registration changed before update")
        self.run("plugins", "update", "biff")
        after = match.re.fullmatch(self._probe(account))
        if not after or self.request.stale(after.group(1), self.release):
            raise PermissionError(
                f"Devin: cannot verify Biff {self.release} and source after update"
            )

    def _announce(self, current: str, *, unscoped: bool) -> None:
        warning = "; scope unknown, may update your Devin account" if unscoped else ""
        self.request.start(
            f"run devin plugins update biff from {current} to latest HEAD "
            f"(expected {self.release}){warning}"
        )
