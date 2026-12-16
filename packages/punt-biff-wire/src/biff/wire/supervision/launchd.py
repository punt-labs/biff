"""The macOS backend: a LaunchAgent in ``~/Library/LaunchAgents``."""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import time
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, Self, final

from biff.wire.supervision.errors import ServiceActionFailedError
from biff.wire.supervision.runner import Supervisor

if TYPE_CHECKING:
    from biff.wire.supervision.spec import ServiceSpec

__all__ = ["LaunchdBackend"]

_THROTTLE_SECONDS = 30
# The ``launchctl print`` keys that say what became of the job.
_DIAGNOSIS_KEYS = (
    "active count",
    "state",
    "runs",
    "pid",
    "immediate reason",
    "last exit code",
    "last exit status",
)


@final
class LaunchdBackend:
    """Runs one service as a per-user LaunchAgent; needs no sudo."""

    __slots__ = ("_plist_path", "_spec", "_target")

    # launchctl bootout returns before the job is gone; a bootstrap that starts
    # too early fails with "Input/output error", so each unload waits and checks.
    UNLOAD_POLL_SECONDS: ClassVar[float] = 0.2
    # launchd sends SIGKILL this long after SIGTERM (its default is about 20 s).
    # biffd's stop gives back the mail it holds within its own budget, so launchd
    # must wait longer than that, and a restart must wait longer than launchd.
    EXIT_TIMEOUT_SECONDS: ClassVar[int] = 40
    UNLOAD_WAIT_SECONDS: ClassVar[float] = 50.0
    # Homebrew on Apple silicon, then Homebrew on Intel, then the system.
    SYSTEM_PATH: ClassVar[tuple[str, ...]] = (
        "/opt/homebrew/bin",
        "/usr/local/bin",
        "/usr/bin",
        "/bin",
    )

    _spec: ServiceSpec
    _plist_path: Path
    _target: str

    def __new__(cls, spec: ServiceSpec) -> Self:
        """Create the backend for *spec*."""
        self = super().__new__(cls)
        self._spec = spec
        self._plist_path = (
            Path.home() / "Library" / "LaunchAgents" / f"{spec.launchd_label}.plist"
        )
        self._target = f"{cls._domain()}/{spec.launchd_label}"
        return self

    @classmethod
    def unavailable_reason(cls) -> str:
        """Return why launchd cannot run a LaunchAgent here, or ``""`` when it can.

        A LaunchAgent loads into the user's GUI domain, which does not exist for
        a login over SSH with no one at the console.
        """
        domain = cls._domain()
        try:
            probe = Supervisor.run("launchctl", "print", domain)
        except FileNotFoundError:
            return "launchctl is not installed"
        except subprocess.TimeoutExpired:
            return f"`launchctl print {domain}` timed out"
        except OSError as exc:
            return f"cannot run launchctl: {exc}"
        if probe.returncode == 0:
            return ""
        said = probe.stderr.strip() or f"exited {probe.returncode}"
        return (
            f"`launchctl print {domain}` failed (no GUI session for this user?): {said}"
        )

    def config_path(self) -> Path:
        """Return the plist path."""
        return self._plist_path

    @classmethod
    def service_path(cls) -> str:
        """Return the ``PATH`` the LaunchAgent runs biffd with.

        launchd gives an agent only ``/usr/bin:/bin:/usr/sbin:/sbin``, and biffd
        names a session's user by running ``gh``, which Homebrew installs in
        ``/opt/homebrew/bin`` on Apple silicon.  Without it biffd falls back to
        the login name and every session gets a different user than its owner
        expects.  The directory ``gh`` is in at install time comes first, so a
        ``gh`` installed elsewhere is found too.
        """
        gh = shutil.which("gh")
        dirs = [
            str(Path.home() / ".local" / "bin"),
            *([str(Path(gh).parent)] if gh else []),
            *cls.SYSTEM_PATH,
        ]
        return ":".join(dict.fromkeys(dirs))

    def plist_bytes(self) -> bytes:
        """Return the plist for the service.

        Output goes to the biff log, with ``~`` expanded because launchd does not.
        ``ThrottleInterval`` bounds a crash loop, which launchd restarts forever.
        ``ExitTimeOut`` is how long launchd waits for a stop before it kills.
        """
        keep_alive: bool | dict[str, bool] = (
            {"SuccessfulExit": False} if self._spec.restart_on_crash_only else True
        )
        log = str(Path(self._spec.log_path).expanduser())
        return plistlib.dumps(
            {
                "Label": self._spec.launchd_label,
                "ProgramArguments": self._spec.resolve_exec_args(),
                "RunAtLoad": True,
                "KeepAlive": keep_alive,
                "ThrottleInterval": _THROTTLE_SECONDS,
                "ExitTimeOut": self.EXIT_TIMEOUT_SECONDS,
                "StandardOutPath": log,
                "StandardErrorPath": log,
                "EnvironmentVariables": {"PATH": self.service_path()},
            }
        )

    def install(self) -> bool:
        """Write the plist and load it; the load starts the service.

        A failure leaves no plist behind, so a later check never finds half an
        install.

        Returns:
            True when the installed plist already matched and the service runs.

        Raises:
            ServiceActionFailedError: launchctl refused; the error carries its stderr.
        """
        content = self.plist_bytes()
        unchanged = self._read_installed() == content
        if unchanged and self.is_active():
            return True
        self._plist_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        Path(self._spec.log_path).expanduser().parent.mkdir(
            mode=0o700, parents=True, exist_ok=True
        )
        temp = self._plist_path.with_name(f"{self._plist_path.name}.{os.getpid()}.tmp")
        temp.write_bytes(content)
        temp.replace(self._plist_path)
        try:
            self._unload(self._spec, self._target)
            self._require("install", "bootstrap", self._domain(), str(self._plist_path))
        except (ServiceActionFailedError, OSError, subprocess.TimeoutExpired):
            self._plist_path.unlink(missing_ok=True)
            raise
        return False

    def uninstall(self) -> None:
        """Unload and remove the plist; a missing plist is not an error.

        The plist is deleted only after launchd confirms the job is gone.

        Raises:
            ServiceActionFailedError: launchctl refused, or the job is still loaded.
        """
        self._unload(self._spec, self._target)
        self._plist_path.unlink(missing_ok=True)

    def start(self) -> bool:
        """Load the plist when it is not loaded, then start the job.

        Raises:
            ServiceActionFailedError: launchctl refused; the error carries its stderr.
        """
        if not self.is_loaded():
            self._require("start", "bootstrap", self._domain(), str(self._plist_path))
        self._require("start", "kickstart", self._target)
        return True

    def stop(self) -> bool:
        """Unload the job so KeepAlive does not bring it back; the plist stays.

        Raises:
            ServiceActionFailedError: launchctl refused, or the job is still loaded.
        """
        self._unload(self._spec, self._target)
        return True

    def restart(self) -> bool:
        """Stop the job with SIGTERM, wait until it is gone, then load and start it.

        ``kickstart -k`` would SIGKILL biffd, so its shutdown handler would not run
        and its port file would stay.  Unloading is a SIGTERM, as systemd's restart
        is, so the two backends behave alike.

        Raises:
            ServiceActionFailedError: launchctl refused; the error carries its stderr.
        """
        self._unload(self._spec, self._target)
        return self.start()

    def is_active(self) -> bool:
        """Return whether launchd reports the job running."""
        result = Supervisor.run("launchctl", "print", self._target)
        return result.returncode == 0 and "state = running" in result.stdout

    def diagnosis(self) -> str:
        """Return the state, run count and last exit code from ``launchctl print``.

        ``launchctl`` prints the exit code after the job's program, arguments and
        environment, so the first lines would not hold it.
        """
        return Supervisor.excerpt(
            "launchctl", "print", self._target, keys=_DIAGNOSIS_KEYS
        )

    def main_pid(self) -> int | None:
        """Return the job's pid from ``launchctl print``, or ``None`` without one."""
        result = Supervisor.run("launchctl", "print", self._target)
        pid = Supervisor.top_level_fields(result.stdout).get("pid", "")
        return int(pid) if pid.isdecimal() else None

    @staticmethod
    def linger_warning() -> str:
        """Return no warning: a LaunchAgent survives logout of the shell."""
        return ""

    @staticmethod
    def _domain() -> str:
        return f"gui/{os.getuid()}"

    def is_loaded(self) -> bool:
        """Return whether launchd has the job loaded, running or not."""
        return self._loaded(self._target)

    @staticmethod
    def _loaded(target: str) -> bool:
        return Supervisor.run("launchctl", "print", target).returncode == 0

    @classmethod
    def _unload(cls, spec: ServiceSpec, target: str) -> None:
        """Boot the job out if it is loaded, and wait until launchd has let it go."""
        if not cls._loaded(target):
            return
        Supervisor.require(
            spec,
            "stop",
            "launchctl",
            "bootout",
            target,
            timeout=Supervisor.STOP_TIMEOUT_SECONDS,
        )
        deadline = time.monotonic() + cls.UNLOAD_WAIT_SECONDS
        while cls._loaded(target):
            if time.monotonic() >= deadline:
                msg = spec.failure_message(
                    "stop", f"{target} is still loaded after bootout"
                )
                raise ServiceActionFailedError(msg)
            time.sleep(cls.UNLOAD_POLL_SECONDS)

    def _read_installed(self) -> bytes:
        try:
            return self._plist_path.read_bytes()
        except FileNotFoundError:
            return b""

    def _require(
        self,
        action: str,
        *args: str,
        timeout: float | None = None,  # None: the default limit
    ) -> None:
        Supervisor.require(self._spec, action, "launchctl", *args, timeout=timeout)
