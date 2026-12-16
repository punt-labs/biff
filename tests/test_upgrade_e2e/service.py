"""The command line and environment the service file gives biffd."""

from __future__ import annotations

import getpass
import plistlib
import shutil
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from biff.wire.supervision.biffd import BIFFD_SPEC
from biff.wire.supervision.launchd import LaunchdBackend

if TYPE_CHECKING:
    import pytest

__all__ = ["ServiceLaunch"]

_SYSTEM_PATH = "/usr/bin:/bin"


@dataclass(frozen=True, slots=True)
class ServiceLaunch:
    """What launchd runs for biffd: the program arguments and nothing but its env.

    Built by the supervision code that ``biff install`` uses, then read back from
    the plist it writes, so the test runs the daemon under the environment the
    shipped service file names, not one the test believes it names.  Nothing is
    loaded into launchd or systemd.
    """

    argv: tuple[str, ...]
    env: dict[str, str]

    @classmethod
    def from_plist(
        cls,
        home: Path,
        port: int,
        monkeypatch: pytest.MonkeyPatch,
        *,
        gh_dir: Path | None,
    ) -> ServiceLaunch:
        """Return the launch the plist for a user whose home is *home* describes.

        The plist is built while ``PATH`` holds *gh_dir* (where the stub ``gh``
        is), or no ``gh`` at all when it is ``None``: the machine the operator
        installed on.  Then every directory with a real ``gh`` in it is taken out
        of the service ``PATH``, whatever the plist put there (``/opt/homebrew/bin``
        here, ``/usr/bin`` on a CI runner), so only the stub can answer.

        *port* replaces the one the service file names (8424, the operator's own
        daemon).  launchd also sets ``HOME``, ``USER`` and ``LOGNAME`` for an agent;
        ``PUNT_TELEMETRY`` keeps the test from reporting.
        """
        build_path = _SYSTEM_PATH if gh_dir is None else f"{gh_dir}:{_SYSTEM_PATH}"
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("PATH", build_path)
        spec = replace(BIFFD_SPEC, extra_args=("--port", str(port)))
        plist = plistlib.loads(LaunchdBackend(spec).plist_bytes())
        dirs = plist["EnvironmentVariables"]["PATH"].split(":")
        kept = [d for d in dirs if Path(d) == gh_dir or not (Path(d) / "gh").exists()]
        user = getpass.getuser()
        env = {
            **plist["EnvironmentVariables"],
            "PATH": ":".join(kept),
            "HOME": str(home),
            "USER": user,
            "LOGNAME": user,
            "PUNT_TELEMETRY": "off",
        }
        return cls(argv=tuple(plist["ProgramArguments"]), env=env)

    @property
    def path(self) -> str:
        """The ``PATH`` the service file gives the daemon."""
        return self.env["PATH"]

    @property
    def gh(self) -> str | None:
        """The ``gh`` the daemon would run, or ``None`` when its ``PATH`` has none."""
        return shutil.which("gh", path=self.path)

    @property
    def login(self) -> str:
        """The OS login name the daemon falls back to."""
        return self.env["USER"]
