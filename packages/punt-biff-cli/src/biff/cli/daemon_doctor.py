"""``biff doctor``'s checks of biffd: unit, process, port, health, token, relay."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version as package_version
from typing import TYPE_CHECKING, Final, Self, final

import typer

from biff.commands.doctor import Diagnostics
from biff.harness.contract import CheckResult
from biff.wire.log_hint import LOG_PATH
from biff.wire.run_dir import RunDir
from biff.wire.supervision.biffd import BIFFD_SPEC
from biff.wire.supervision.health import (
    Health,
    HealthProbe,
    HealthProbes,
    HealthUnavailableError,
)
from biff.wire.supervision.host import Detection, ServiceHost
from biff.wire.supervision.port import PortProbe

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from biff.wire.supervision.spec import ServiceSpec

__all__ = ["DaemonChecks", "DaemonDiagnostics"]

_HEALTH_SECONDS: Final = 1.0
_START: Final = "run: biff daemon start"
_RESTART: Final = "run: biff daemon restart"
_UNKNOWN_VERSION: Final = "unknown"


@final
class DaemonDiagnostics(Diagnostics):
    """Doctor's report with biffd's checks after the others."""

    __slots__ = ()

    def _checks(self) -> Iterator[CheckResult]:
        yield from super()._checks()
        yield from DaemonChecks.for_host().checks()

    def summary(self) -> int:
        """Show host health once and keep the same required checks as verbose mode."""
        return _HealthSummary.collect(self._checks()).show()


@dataclass(frozen=True, slots=True)
class _HealthSummary:
    """Report actionable problems once and group optional session probes."""

    checks: tuple[CheckResult, ...]

    @classmethod
    def collect(cls, checks: Iterator[CheckResult]) -> Self:
        """Print completed health checks while the remaining probes run."""
        results: list[CheckResult] = []
        for check in checks:
            cls._status(check)
            results.append(check)
        return cls(tuple(results))

    def show(self) -> int:
        """Preserve the exit status and the details of every required failure."""
        failed = self._failures()
        self._channels()
        self._advice()
        status = (
            f"{len(failed)} required check(s) failed."
            if failed
            else "All required checks passed."
        )
        typer.echo(f"\n{status}  Details: biff doctor --verbose")
        return int(bool(failed))

    def _failures(self) -> list[CheckResult]:
        return [c for c in self.checks if c.required and not c.passed]

    @staticmethod
    def _status(check: CheckResult) -> None:
        visible = {"Plugin", "Relay", "NATS relay", "biffd health"}
        if not check.passed:
            if check.required:
                typer.echo(f"  ✗ {check.name}: {check.message}")
        elif check.name in visible:
            label = "Daemon" if check.name == "biffd health" else check.name
            typer.echo(f"  ✓ {label}: {check.message}")

    def _channels(self) -> None:
        sessions = [c for c in self.checks if c.name == "Channel" and not c.required]
        if sessions:
            typer.echo(f"  · Channels: {self._channel_status(sessions)}")

    @staticmethod
    def _channel_status(sessions: list[CheckResult]) -> str:
        if len(sessions) == 1 and ": channel " not in sessions[0].message:
            return sessions[0].message
        live = sum(c.passed for c in sessions)
        return f"{live} confirmed, {len(sessions) - live} unconfirmed"

    def _advice(self) -> None:
        notes = dict.fromkeys(self._notes())
        if notes:
            typer.echo("\nAdvisories")
            for note in notes:
                typer.echo(f"  • {note}")

    def _notes(self) -> Iterator[str]:
        for check in self.checks:
            if check.name == "biffd relay" and "WARNING " in check.message:
                yield "Relay: " + check.message.partition("WARNING ")[2]
            elif self._advisory(check):
                yield self._note(check)

    @staticmethod
    def _advisory(check: CheckResult) -> bool:
        return not check.required and not check.passed and check.name != "Channel"

    def _note(self, check: CheckResult) -> str:
        if self._service_note(check) and self._unsupervised():
            return "Daemon service not installed. See biff daemon status."
        return self._detail(check)

    @staticmethod
    def _service_note(check: CheckResult) -> bool:
        if check.name == "biffd port":
            return "is free, so biffd is not listening" in check.message
        if check.name == "biffd token":
            return check.message.startswith("missing at ")
        return check.name in {
            "biffd unit",
            "biffd running",
            "biffd health",
            "biffd relay",
            "biffd version",
        }

    def _unsupervised(self) -> bool:
        return any(c.name == "biffd checks" for c in self.checks)

    @staticmethod
    def _detail(check: CheckResult) -> str:
        if check.message.startswith("not in a git repo"):
            return "Run inside a Git checkout to check repository settings."
        if check.name == "CI workflow" and "BIFF_RELAY_URL" in check.message:
            return _HealthSummary._ci_hint(check.message)
        return f"{check.name}: {check.message}"

    @staticmethod
    def _ci_hint(message: str) -> str:
        override = "relay.allow_env_override: true"
        suffix = f" and {override}" if override in message else ""
        return f"CI: configure a network relay or set BIFF_RELAY_URL{suffix}."


@final
class DaemonChecks:
    """The checks of biffd; each failure names the command that repairs it.

    A running daemon must match the CLI exactly, even without a service unit.
    A port held by another program fails doctor only for an installed unit.
    """

    __slots__ = ("_client_version", "_host", "_run_dir", "_spec")

    _host: Detection
    _run_dir: RunDir
    _client_version: str
    _spec: ServiceSpec

    def __new__(
        cls,
        host: Detection,
        run_dir: RunDir,
        client_version: str,
        *,
        spec: ServiceSpec = BIFFD_SPEC,
    ) -> Self:
        """Check biffd as *host*'s manager supervises it, with files in *run_dir*."""
        self = super().__new__(cls)
        self._host = host
        self._run_dir = run_dir
        self._client_version = client_version
        self._spec = spec
        return self

    @classmethod
    def for_host(cls) -> Self:
        """Return the checks for this host and this biff version."""
        try:
            client = package_version("punt-biff-cli")
        except PackageNotFoundError:
            client = _UNKNOWN_VERSION
        return cls(ServiceHost.detect(BIFFD_SPEC), RunDir.default(), client)

    def checks(self) -> Iterator[CheckResult]:
        """Run the checks, yielding each as it finishes; none raises."""
        installed = self._is_installed()
        port, port_problem = self._port()
        health = self._health(port)
        if not installed:
            yield CheckResult(
                "biffd checks",
                passed=True,
                message=(
                    "no installed unit; checks are advisory except for a running "
                    "daemon's version (run: biff daemon install)"
                ),
                required=False,
            )
        yield self._guard("biffd unit", self._unit)
        yield self._guard("biffd running", lambda: self._running(health))
        yield port_problem or self._guard(
            "biffd port", lambda: self._port_owner(port, installed=installed)
        )
        yield self._guard("biffd health", lambda: self._health_result(health, port))
        yield self._guard("biffd token", lambda: self._token(self._run_dir))
        yield self._guard(
            "biffd version",
            lambda: self._version(health, self._client_version),
        )
        yield self._guard("biffd relay", lambda: self._relay_result(health))

    def _is_installed(self) -> bool:
        backend = self._host.backend
        try:
            return backend is not None and backend.config_path().exists()
        except OSError:
            return False

    @classmethod
    def _guard(cls, name: str, check: Callable[[], CheckResult]) -> CheckResult:
        """Run *check*; a failing supervisor or file is a failed line, not a crash."""
        try:
            return check()
        except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
            return cls._fail(name, f"could not check ({exc})")

    @staticmethod
    def _pass(name: str, message: str, *, required: bool = False) -> CheckResult:
        return CheckResult(name, passed=True, message=message, required=required)

    @staticmethod
    def _fail(name: str, message: str, *, required: bool = False) -> CheckResult:
        return CheckResult(name, passed=False, message=message, required=required)

    def _port(self) -> tuple[int, CheckResult | None]:
        """Return the port to check, and a failed result when its record is unreadable.

        The recorded port is tried first, then the unit's, so a stale record left
        by a crash does not hide a healthy daemon.
        """
        try:
            recorded = self._run_dir.read_port()
        except (OSError, ValueError) as exc:
            problem = self._fail("biffd port", f"{exc}; remove it, then {_RESTART}")
            return self._spec.health_port, problem
        live = HealthProbes(recorded, self._spec.health_port).live_port(_HEALTH_SECONDS)
        return (recorded if live is None else live), None

    @staticmethod
    def _health(port: int) -> Health | HealthUnavailableError:
        try:
            return HealthProbe(port).fetch(_HEALTH_SECONDS)
        except HealthUnavailableError as exc:
            return exc

    def _unit(self) -> CheckResult:
        name = "biffd unit"
        backend = self._host.backend
        if backend is None:
            if self._host.status == "unreachable":
                return self._fail(
                    name,
                    f"the service manager does not answer ({self._host.reason}); "
                    "biffd is not supervised here (start it with: biff daemon serve)",
                )
            return self._pass(
                name,
                "no service manager here; biffd is not supervised (start it with: "
                "biff daemon serve)",
            )
        path = backend.config_path()
        if path.exists():
            return self._pass(name, f"installed ({path})")
        return self._fail(name, "not installed (run: biff daemon install)")

    def _running(self, health: Health | HealthUnavailableError) -> CheckResult:
        name = "biffd running"
        backend = self._host.backend
        up = isinstance(health, Health) if backend is None else backend.is_active()
        if up:
            return self._pass(name, "running")
        return self._fail(name, f"not running ({_START})")

    @classmethod
    def _port_owner(cls, port: int, *, installed: bool) -> CheckResult:
        name = "biffd port"
        state = PortProbe(port).state()
        if state == "ours":
            return cls._pass(name, f"{port} is held by biffd", required=installed)
        if state == "free":
            return cls._fail(
                name, f"{port} is free, so biffd is not listening ({_START})"
            )
        lsof = f"lsof -nP -iTCP:{port} -sTCP:LISTEN"
        if state == "unresponsive":
            return cls._fail(
                name,
                f"{port} is held but does not answer /health; {_RESTART}, or see "
                f"what holds it with: {lsof}",
            )
        return cls._fail(
            name,
            f"{port} is held by another program; see what holds it with: {lsof}",
            required=installed,
        )

    @classmethod
    def _health_result(
        cls, health: Health | HealthUnavailableError, port: int
    ) -> CheckResult:
        name = "biffd health"
        if isinstance(health, Health):
            return cls._pass(
                name, f"answers on {port} (up {health.uptime_seconds:.0f}s)"
            )
        return cls._fail(
            name,
            f"no answer within {_HEALTH_SECONDS:g}s ({health}); {_RESTART}; "
            f"see {LOG_PATH}",
        )

    @classmethod
    def _token(cls, run_dir: RunDir) -> CheckResult:
        name = "biffd token"
        path = run_dir.token_path
        try:
            run_dir.read_token()
        except FileNotFoundError:
            return cls._fail(
                name, f"missing at {path}; biffd creates it at startup ({_RESTART})"
            )
        except (PermissionError, ValueError) as exc:
            return cls._fail(name, str(exc))
        return cls._pass(name, f"{path} is private (mode 0600)")

    @classmethod
    def _version(
        cls,
        health: Health | HealthUnavailableError,
        client_version: str,
    ) -> CheckResult:
        name = "biffd version"
        if not isinstance(health, Health):
            return cls._fail(
                name,
                f"cannot read the daemon's version: it is not answering ({_START})",
            )
        comparable = client_version != _UNKNOWN_VERSION
        if health.version == client_version:
            return cls._pass(name, health.version, required=comparable)
        return cls._fail(
            name,
            f"daemon {health.version}, client {client_version}; {_RESTART}",
            required=comparable,
        )

    @classmethod
    def _relay_result(cls, health: Health | HealthUnavailableError) -> CheckResult:
        """Say the relay is not reported yet; asking would register a session.

        biffd has no method that returns its relay connections without opening a
        session, and a session opened by doctor would take part in mail routing.
        """
        name = "biffd relay"
        if not isinstance(health, Health):
            return cls._fail(
                name, f"cannot check the relay: biffd is not answering ({_START})"
            )
        seeded = (
            f"; started with {health.relay_seed}, which every client is served by"
            if health.relay_seed and health.relay_seed != "none"
            else ""
        )
        changed = (
            f"; WARNING {health.relay_seed_note}: sessions opened under the others "
            "are kept dormant"
            if health.relay_seed_note
            else ""
        )
        return cls._pass(
            name,
            "connections not reported by biffd yet: no daemon method returns them "
            f"without registering a session{seeded}{changed}",
        )
