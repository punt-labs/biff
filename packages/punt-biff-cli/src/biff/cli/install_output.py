"""Present installation plans without changing the plain-text automation format."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from importlib.metadata import version
from typing import TYPE_CHECKING, ClassVar

import typer
from rich.console import Console
from rich.table import Table
from rich.text import Text

if TYPE_CHECKING:
    from biff.cli.install import Host, InstallPlan


@dataclass(frozen=True, slots=True)
class InstallOutput:
    """Use the same host decisions for preview, execution and the final receipt."""

    plan: InstallPlan
    LABELS: ClassVar[dict[str, str]] = {
        "claude": "Claude Code",
        "devin": "Devin",
        "pi": "Pi",
        "opencode": "OpenCode",
    }

    @staticmethod
    def heading(*, dry_run: bool) -> str:
        """Mark a read-only preview before any host results."""
        return "Preview" if dry_run else "Install"

    def show(self, action: str) -> None:
        """Wrap long explanations without printing terminal escapes to pipes."""
        if not sys.stdout.isatty():
            self._plain(action)
            return
        console = Console(highlight=False, markup=False)
        console.print(f"Biff {version('punt-biff')}  ·  {action}", style="bold cyan")
        table = Table.grid(padding=(0, 2))
        table.add_column(style="bold", no_wrap=True)
        table.add_column(style="dim", no_wrap=True)
        table.add_column()
        for host in self.plan.hosts:
            table.add_row(self.LABELS[host.name], host.version, self._status(host))
        console.print(table)

    def _plain(self, action: str) -> None:
        names = ",".join(self.plan.executables()) or "none"
        typer.echo(f"Biff {version('punt-biff')} · {action}\nSelected plugins: {names}")
        for host in self.plan.hosts:
            typer.echo(
                f"{host.name}: {host.reason or 'selected'} {host.version}".rstrip()
            )

    @staticmethod
    def _status(host: Host) -> Text:
        if not host.reason:
            return Text("✓ Selected", style="green")
        labels = {"missing": "Not found", "skipped": "Not selected"}
        if host.reason in labels:
            return Text(labels[host.reason], style="dim")
        reason = host.reason
        if reason.startswith("skipped ("):
            reason = reason[9:-1]
        return Text(reason.removeprefix(host.name.capitalize() + ": "), style="yellow")

    def complete(self) -> None:
        """Print success only after the installation transaction commits."""
        names = ", ".join(self.LABELS[n] for n in self.plan.executables())
        if names:
            typer.secho(f"✓ Verified: {names}", fg="green", bold=True)
        if "claude" in self.plan.executables():
            typer.echo("Restart Claude Code to activate Biff.")
