"""Resolve consent and native updates before starting reversible Biff changes."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

import typer

from biff.cli.bridge_policy import BridgePlan, OutdatedProxyError
from biff.cli.devin_upgrade import DEVIN_CURRENT
from biff.cli.install import Host, InstallPlan, MachineScope
from biff.cli.proxy_upgrade import ProxyUpgrade

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import TextIO

    from biff.cli.harness_install import HarnessInstall


@dataclass(frozen=True, slots=True)
class InstallConsent:
    """Read an explicit yes from the foreground terminal, never the script pipe."""

    interactive: bool

    @staticmethod
    def _terminal() -> TextIO:
        if os.tcgetpgrp(sys.stderr.fileno()) != os.getpgrp():
            raise OSError("background installation")
        return Path("/dev/tty").open(encoding="utf-8")

    def available(self) -> bool:
        """Return whether this invocation permits a terminal prompt."""
        return self.interactive and sys.stderr.isatty()

    @staticmethod
    def _message(question: str) -> str:
        return "".join(c if c.isprintable() else " " for c in question)

    def confirm(self, question: str) -> bool:
        """Decline on EOF, redirection, disabled prompts or no controlling terminal."""
        if not self.available():
            return False
        try:
            with self._terminal() as terminal:
                typer.echo(f"{self._message(question)} [y/N] ", err=True, nl=False)
                return terminal.readline().strip().casefold() in {"yes", "y"}
        except (OSError, UnicodeError):
            return False


@dataclass(slots=True)
class _Decision:
    """Distinguish a declined change from an approved command that failed."""

    _consent: InstallConsent
    _approved: bool = False

    def ask(self, question: str) -> bool:
        self._approved = self._consent.confirm(question)
        return self._approved

    def refused(self, reason: str) -> str:
        if self._approved and reason:
            raise RuntimeError(reason)
        return reason


@dataclass(frozen=True, slots=True)
class InstallUpdates:
    """Check every selected manager before asking about any shared dependency."""

    manager: Callable[[Host], HarnessInstall]
    consent: InstallConsent
    dry_run: bool

    def resolve(self, plan: InstallPlan) -> InstallPlan:
        """Keep an automatic refusal local to the hosts that need the update."""
        if plan.unavailable():
            return plan
        hosts = tuple(self._inspect(host) for host in plan.hosts)
        inspected = replace(plan, hosts=hosts)
        if inspected.unavailable():
            return inspected
        ready = self._proxy(inspected)
        if self.dry_run or ready.unavailable():
            return ready
        return replace(ready, hosts=tuple(self._update(h) for h in ready.hosts))

    def _inspect(self, host: Host) -> Host:
        if host.reason:
            return host
        native = self.manager(host)
        if host.name in {"claude", "devin"}:
            try:
                action = native.upgrade(self.consent.confirm, dry_run=True)
            except RuntimeError as exc:
                return self._skip(host, str(exc))
            if action:
                return self._pending(host, action)
        reason = native.preflight(automatic=True, dry_run=self.dry_run)
        return self._skip(host, reason) if reason else host

    def _pending(self, host: Host, action: str) -> Host:
        if action == DEVIN_CURRENT:
            return replace(host, action=action, external=True)
        if not self.consent.available():
            return self._skip(host, f"needs confirmation: {action}")
        return replace(host, action=action)

    def _update(self, host: Host) -> Host:
        if host.reason or host.external or not host.action:
            return host
        native = self.manager(host)
        decision = _Decision(self.consent)
        result = native.upgrade(decision.ask, dry_run=False)
        if result and result != DEVIN_CURRENT:
            return self._skip(host, decision.refused(result))
        fresh = self._refresh(host)
        if result == DEVIN_CURRENT:
            return replace(fresh, external=True, action=result)
        reason = native.preflight(automatic=True)
        return self._skip(fresh, reason) if reason else fresh

    @staticmethod
    def _refresh(host: Host) -> Host:
        fresh = Host.detect(host.name)
        if fresh.reason or fresh.executable != host.executable:
            raise RuntimeError(f"{host.name}: manager changed during upgrade")
        return fresh

    @staticmethod
    def _skip(host: Host, reason: str) -> Host:
        return replace(host, reason=f"skipped ({reason})", action="", external=False)

    def _proxy(self, plan: InstallPlan) -> InstallPlan:
        bridges = BridgePlan.resolve(tuple(plan.executables()))
        try:
            for name in bridges.bridges:
                MachineScope.check_profile(name)
            return self._prepare(plan, bridges)
        except ValueError as exc:
            raise RuntimeError(str(exc)) from exc

    def _prepare(self, plan: InstallPlan, bridges: BridgePlan) -> InstallPlan:
        try:
            bridges.preflight()
            return plan
        except OutdatedProxyError:
            decision = _Decision(self.consent)
            reason = decision.refused(
                ProxyUpgrade.prepare(decision.ask, dry_run=self.dry_run)
            )
        if not reason:
            bridges.preflight()
            return plan
        if self.dry_run and reason.startswith("would upgrade "):
            typer.echo(reason)
            return plan
        hosts = tuple(
            self._skip(h, reason) if h.name in bridges.bridges else h
            for h in plan.hosts
        )
        return replace(plan, hosts=hosts)

    def verify_external(self, host: Host) -> None:
        """Recheck externally managed registrations without writing a receipt."""
        native = self.manager(replace(host, external=False))
        if native.upgrade(self.consent.confirm, dry_run=True) != DEVIN_CURRENT:
            raise RuntimeError(f"{host.name}: registration changed during installation")
