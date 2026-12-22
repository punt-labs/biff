"""Present installation plans without changing the plain-text automation format."""

from __future__ import annotations

import os
import shutil
import sys
from contextlib import contextmanager, redirect_stdout
from dataclasses import dataclass
from importlib.metadata import version
from io import StringIO
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

import typer
from rich.console import Console
from rich.table import Table
from rich.text import Text

if TYPE_CHECKING:
    from collections.abc import Generator
    from typing import TextIO

    from biff.cli.install import Host, InstallPlan


@dataclass(frozen=True, slots=True)
class InstallConsent:
    """Read an explicit yes from the foreground terminal, never the script pipe."""

    interactive: bool

    @staticmethod
    def _terminal() -> TextIO:
        if os.tcgetpgrp(sys.stderr.fileno()) != os.getpgrp():
            raise OSError("background installation")
        return Path("/dev/tty").open(encoding="utf-8")

    def confirm(self, question: str) -> bool:
        """Decline on EOF, redirection, disabled prompts or no controlling terminal."""
        if not self.interactive or not sys.stderr.isatty():
            return False
        try:
            with self._terminal() as terminal:
                message = "".join(c if c.isprintable() else " " for c in question)
                typer.echo(f"{message} [y/N] ", err=True, nl=False)
                return terminal.readline().strip().casefold() in {"yes", "y"}
        except (OSError, UnicodeError):
            return False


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
        size = shutil.get_terminal_size()
        console = Console(
            highlight=False,
            markup=False,
            color_system=None if os.getenv("NO_COLOR") else "auto",
            width=size.columns,
            height=size.lines,
        )
        console.print(f"Biff {version('punt-biff')}  ·  {action}", style="bold cyan")
        self._table(console)

    def _table(self, console: Console) -> None:
        if console.width < 60:
            for host in self.plan.hosts:
                label = f"{self.LABELS[host.name]} {host.version}".rstrip()
                console.print(Text(label, style="bold"))
                console.print("  ", self._status(host), sep="")
            return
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

    @staticmethod
    @contextmanager
    def diagnostics() -> Generator[None]:
        """Keep diagnostic details in logs and display them on terminal failures."""
        if not sys.stdout.isatty():
            yield
            return
        report = StringIO()
        try:
            with redirect_stdout(report):
                yield
        except BaseException:
            typer.echo(report.getvalue(), nl=False)
            raise
        InstallOutput._summary(report.getvalue())

    @staticmethod
    def _summary(report: str) -> None:
        notes = report.count("  ○ ")
        for line in report.splitlines():
            if line.startswith("  ○ gh CLI:"):
                typer.echo("  ○ GitHub identity unavailable (optional).")
        suffix = f" Advisories: {notes}." if notes else ""
        typer.echo(f"✓ Required checks passed.{suffix} Details: biff doctor")

    def managed(self) -> None:
        """List only the integrations verified against installation receipts."""
        names = ", ".join(self.LABELS[n] for n in self.plan.executables())
        typer.echo(f"  ✓ Managed plugins: {names}")

    def complete(self) -> None:
        """Print success only after the installation transaction commits."""
        names = ", ".join(self.LABELS[n] for n in self.plan.executables())
        if names:
            self._verified(names)
        if "claude" in self.plan.executables():
            typer.echo("Biff will load in your next Claude Code session.")

    @staticmethod
    def _verified(names: str) -> None:
        typer.secho(
            f"✓ Verified: {names}",
            fg="green",
            bold=True,
            color=False if os.getenv("NO_COLOR") else None,
        )
