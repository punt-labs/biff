"""Apply native updates before starting reversible Biff changes."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

import typer

from biff.cli.bridge_policy import BridgePlan, OutdatedProxyError
from biff.cli.devin_upgrade import DEVIN_CURRENT
from biff.cli.install import Host, InstallPlan, MachineScope
from biff.cli.native_upgrade import NativeUpgrade
from biff.cli.proxy_upgrade import ProxyUpgrade

if TYPE_CHECKING:
    from collections.abc import Callable

    from biff.cli.harness_install import HarnessInstall


@dataclass(frozen=True, slots=True)
class InstallUpdates:
    """Check every selected manager before changing any shared dependency."""

    manager: Callable[[Host], HarnessInstall]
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
        try:
            return self._check(host)
        except (OSError, RuntimeError, ValueError) as exc:
            return self._skip(host, str(exc) or "native inspection failed")

    def _check(self, host: Host) -> Host:
        native = self.manager(host)
        if host.name in {"claude", "devin"}:
            action = native.upgrade(dry_run=True)
            if action:
                return self._pending(host, action)
        reason = native.preflight(automatic=True, dry_run=self.dry_run)
        return self._skip(host, reason) if reason else host

    @staticmethod
    def _pending(host: Host, action: str) -> Host:
        if action == DEVIN_CURRENT:
            return replace(host, action=action, external=True)
        return replace(host, action=action)

    def _update(self, host: Host) -> Host:
        if host.reason or host.external or not host.action:
            return host
        native = self.manager(host)
        try:
            return self._recheck(host, native, native.upgrade(dry_run=False))
        except NativeUpgrade.NewerReleaseError as exc:
            return self._skip(host, str(exc))

    def _recheck(self, host: Host, native: HarnessInstall, result: str) -> Host:
        if result and result != DEVIN_CURRENT:
            raise RuntimeError(result)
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
            bridges.preflight()
        except OutdatedProxyError:
            return self._upgrade_proxy(plan, bridges)
        except ValueError as exc:
            return self._without_bridges(plan, bridges, str(exc))
        return plan

    def _upgrade_proxy(self, plan: InstallPlan, bridges: BridgePlan) -> InstallPlan:
        reason = ProxyUpgrade.prepare(dry_run=self.dry_run)
        if not reason:
            try:
                bridges.preflight()
            except ValueError as exc:
                raise RuntimeError(str(exc)) from exc
            return plan
        if self.dry_run and reason.startswith("would upgrade "):
            typer.echo(reason)
            return plan
        return self._without_bridges(plan, bridges, reason)

    def _without_bridges(
        self, plan: InstallPlan, bridges: BridgePlan, reason: str
    ) -> InstallPlan:
        """Keep the hosts that do not depend on the proxy."""
        hosts = tuple(
            self._skip(h, reason) if h.name in bridges.bridges else h
            for h in plan.hosts
        )
        return replace(plan, hosts=hosts)

    def verify_external(self, host: Host) -> None:
        """Recheck externally managed registrations without writing a receipt."""
        native = self.manager(replace(host, external=False))
        if native.upgrade(dry_run=True) != DEVIN_CURRENT:
            raise RuntimeError(f"{host.name}: registration changed during installation")
