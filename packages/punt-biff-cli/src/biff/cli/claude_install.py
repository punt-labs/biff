"""Verify Claude's user plugin and marketplace before native changes."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from pydantic import TypeAdapter

from biff.cli.harness_receipt import HarnessReceipt
from biff.cli.native_upgrade import NativeUpgrade

MARKET = "https://github.com/punt-labs/claude-plugins.git"
PLUGIN = "biff@punt-labs"


@dataclass(frozen=True, slots=True)
class ClaudeRegistration:
    """Keep marketplace identity, scope checks and user updates together."""

    run: Callable[..., str]

    class UnavailableError(RuntimeError):
        """A disabled, managed or unofficial installation must be left alone."""

    def _list(self, *args: str) -> list[dict[str, object]]:
        try:
            return TypeAdapter(list[dict[str, object]]).validate_json(self.run(*args))
        except ValueError as exc:
            raise RuntimeError("Invalid claude inventory") from exc

    def marketplace(self) -> bool:
        """Refuse to redirect a named marketplace to a different source."""
        rows = self._list("plugin", "marketplace", "list", "--json")
        matches = [row for row in rows if row.get("name") == "punt-labs"]
        if not matches:
            return False
        if len(matches) != 1 or not self._trusted_market(matches[0]):
            raise RuntimeError(
                f"claude: Check punt-labs marketplace: expected {MARKET}"
            )
        return True

    @staticmethod
    def _trusted_market(row: dict[str, object]) -> bool:
        if row.get("source") == "github":
            return (
                row.get("repo") == "punt-labs/claude-plugins"
                and row.get("url", MARKET) == MARKET
            )
        return (
            row.get("source", "git") == "git"
            and row.get("url") == MARKET
            and "repo" not in row
        )

    def current(self) -> str:
        """Require one official enabled user plugin or none."""
        rows = self._list("plugin", "list", "--json")
        matches = [row for row in rows if str(row.get("id")).split("@")[0] == "biff"]
        if not matches:
            return ""
        if len(matches) != 1 or matches[0].get("id") != PLUGIN:
            raise self.UnavailableError("Claude: ambiguous or unofficial Biff source")
        return self._version(matches[0])

    def _version(self, row: dict[str, object]) -> str:
        if row.get("scope") != "user" or row.get("enabled") is not True:
            raise self.UnavailableError("Claude: disabled or managed scope")
        version = str(row.get("version"))
        if not re.fullmatch(NativeUpgrade.VERSION, version):
            raise RuntimeError("claude: invalid plugin version")
        return version

    def upgrade(
        self, request: NativeUpgrade, target: str, receipt: HarnessReceipt
    ) -> None:
        """Refresh the official marketplace, then verify the actual user version."""
        current = self.current()
        if not request.stale(current, target):
            return
        owned = receipt.owned()
        if owned and owned != current:
            raise PermissionError("Claude: plugin differs from installation receipt")
        self._require_market()
        request.start(
            f"refresh the punt-labs marketplace and update user {PLUGIN} "
            f"from {current} to the latest release (expected {target})"
        )
        self._refresh(current)
        actual = self.current()
        self._record(receipt, owned, actual)
        # A newer result raises here; an older or missing one fails below.
        request.stale(actual, target)
        if actual != target:
            raise RuntimeError(f"claude: expected {target}, found {actual or 'absent'}")

    @staticmethod
    def _record(receipt: HarnessReceipt, owned: str, actual: str) -> None:
        if owned and actual:
            if receipt.owned() != owned:
                raise RuntimeError("Claude: ownership changed during update")
            receipt.record(actual)

    def _refresh(self, current: str) -> None:
        self._require_market()
        if self.current() != current:
            raise PermissionError("Claude: plugin changed before update")
        self.run("plugin", "marketplace", "update", "punt-labs")
        self._require_market()
        if self.current() == current:
            self.run("plugin", "update", PLUGIN, "--scope", "user")
            self._require_market()

    def _require_market(self) -> None:
        if not self.marketplace():
            raise PermissionError("Claude: missing punt-labs marketplace")

    def ensure_market(self, undo: list[Callable[[], None]]) -> None:
        """Record removal before adding the marketplace for the first time."""
        if not self.marketplace():
            undo.append(self._undo_market)
            self.run("plugin", "marketplace", "add", MARKET)

    def _undo_market(self) -> None:
        """Remove the marketplace only when no plugin still uses it."""
        if self.marketplace() and not any(
            str(row.get("id")).endswith("@punt-labs")
            for row in self._list("plugin", "list", "--json")
        ):
            self.run("plugin", "marketplace", "remove", "punt-labs")
