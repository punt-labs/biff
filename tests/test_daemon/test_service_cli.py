"""``biff daemon install|uninstall|start|stop|restart|status`` and ``biff install``."""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import TYPE_CHECKING, override

import pytest
from typer.testing import CliRunner

from biff.__main__ import app
from biff.cli.admin import AdminCommands
from biff.cli.harness_install import HarnessInstall
from biff.wire import lifecycle, run_dir
from biff.wire.default_port import DEFAULT_PORT
from biff.wire.run_dir import RunDir
from biff.wire.supervision import port as port_module
from biff.wire.supervision.biffd import BIFFD_SPEC
from biff.wire.supervision.health import HealthProbe
from biff.wire.supervision.holder import Holder
from biff.wire.supervision.port import PortProbe
from tests._unused import unused
from tests.test_supervision.fake_backend import (
    FailingUninstall,
    FakeBackend,
    LoadedBackend,
    PiddedBackend,
    RaisingBackend,
)
from tests.test_supervision.patching import (
    host_has,
    host_unreachable,
    leftover_is,
    no_claude,
    port_answers,
    port_holder,
    port_is,
)

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

runner = CliRunner()
_REAL_WAIT = PortProbe.wait_until_answering  # captured before any test patches it


class _FakeClock:
    """A clock that advances only when the code under test sleeps.

    A loop that reads the time without ever sleeping would spin forever, so
    the clock fails the test after too many reads in a row.
    """

    _MAX_READS_WITHOUT_SLEEP = 1000

    def __init__(self) -> None:
        self._now = 0.0
        self._reads = 0

    def monotonic(self) -> float:
        self._reads += 1
        if self._reads > self._MAX_READS_WITHOUT_SLEEP:
            pytest.fail("the clock was read over and over but never slept")
        return self._now

    def sleep(self, seconds: float) -> None:
        self._reads = 0
        self._now += seconds


def _unused_port() -> int:
    """Return a loopback port nothing listens on."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A throwaway home that holds the ``biffd`` executable."""
    binary = tmp_path / ".local" / "bin" / "biffd"
    binary.parent.mkdir(parents=True)
    binary.write_text("#!/bin/sh\n")
    binary.chmod(0o755)
    monkeypatch.setenv("HOME", str(tmp_path))
    # biffd is only in the home above, not in the venv's bin on PATH.
    monkeypatch.setenv("PATH", str(tmp_path / "nowhere"))
    monkeypatch.setattr(sys, "executable", str(tmp_path / "py" / "python"))
    port_is(monkeypatch, "free")
    port_answers(monkeypatch, answers=True)
    # status probes the recorded port (the default when none is recorded) and
    # then the unit's port; point both off a real biffd's 8424.
    unused = _unused_port()
    monkeypatch.setattr(run_dir, "DEFAULT_PORT", unused)
    unit = replace(BIFFD_SPEC, health_port=unused)
    monkeypatch.setattr("biff.wire.lifecycle.BIFFD_SPEC", unit)
    return tmp_path


@pytest.fixture
def backend(home: Path, monkeypatch: pytest.MonkeyPatch) -> FakeBackend:
    """The host has a service manager; this is its backend."""
    fake = FakeBackend(home / "units" / "biffd.service")
    host_has(monkeypatch, fake)
    return fake


@pytest.fixture
def no_manager(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The host has no service manager, as in a container."""
    unused(home)
    host_has(monkeypatch, None)


class _Health(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = json.dumps(
            {"version": "9.9.9", "uptime_seconds": 12.5, "pid": 4321}
        ).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body)

    @override
    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        return


@pytest.fixture
def unit_port(home: Path) -> Iterator[int]:
    """A loopback listener that answers ``/health`` on the unit's own port."""
    unused(home)
    port = RunDir.default().read_port()
    server = HTTPServer(("127.0.0.1", port), _Health)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield port
    server.shutdown()
    server.server_close()


@pytest.fixture
def live_biffd(home: Path) -> Iterator[int]:
    """A loopback listener that answers ``/health``, recorded as biffd's port."""
    unused(home)
    server = HTTPServer(("127.0.0.1", 0), _Health)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    RunDir.default().write_port(port)
    yield port
    server.shutdown()
    server.server_close()


class TestFakeClock:
    def test_a_loop_that_never_sleeps_fails_instead_of_hanging(self) -> None:
        clock = _FakeClock()
        with pytest.raises(pytest.fail.Exception, match="never slept"):
            while clock.monotonic() < 1.0:
                pass


class TestDaemonInstall:
    def test_install_registers_the_unit(self, backend: FakeBackend) -> None:
        result = runner.invoke(app, ["daemon", "install"])
        assert (result.exit_code, backend.calls) == (0, ["install"]), result.output

    def test_install_reports_running_and_where(self, backend: FakeBackend) -> None:
        result = runner.invoke(app, ["daemon", "install"])
        assert "biffd running." in result.output
        assert str(backend.config_path()) in result.output

    @pytest.mark.usefixtures("no_manager")
    def test_install_without_a_manager_exits_3_and_names_the_alternative(self) -> None:
        result = runner.invoke(app, ["daemon", "install"])
        assert (result.exit_code, "biff daemon serve" in result.output) == (3, True)

    @pytest.mark.usefixtures("backend")
    def test_install_without_the_executable_names_it(self, tmp_path: Path) -> None:
        (tmp_path / ".local" / "bin" / "biffd").unlink()
        result = runner.invoke(app, ["daemon", "install"])
        assert (result.exit_code, "Cannot find biffd" in result.output) == (1, True)

    def test_install_over_a_foreign_listener_is_refused(
        self, backend: FakeBackend, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        port_is(monkeypatch, "foreign")
        result = runner.invoke(app, ["daemon", "install"])
        assert (result.exit_code, backend.calls) == (1, [])


class TestDaemonControl:
    def test_uninstall_removes_the_unit(self, backend: FakeBackend) -> None:
        runner.invoke(app, ["daemon", "install"])
        result = runner.invoke(app, ["daemon", "uninstall"])
        assert (result.exit_code, backend.config_path().exists()) == (0, False)

    @pytest.mark.usefixtures("no_manager")
    def test_uninstall_without_a_manager_is_a_no_op(self) -> None:
        result = runner.invoke(app, ["daemon", "uninstall"])
        assert result.exit_code == 0, result.output

    @pytest.mark.usefixtures("backend")
    def test_start_before_install_names_the_repair(self) -> None:
        result = runner.invoke(app, ["daemon", "start"])
        assert (result.exit_code, "biff daemon install" in result.output) == (1, True)

    @pytest.mark.parametrize("verb", ["start", "restart"])
    def test_a_slow_start_says_on_stderr_that_it_is_waiting(
        self, backend: FakeBackend, monkeypatch: pytest.MonkeyPatch, verb: str
    ) -> None:
        # Real wait loop on a fake clock: biffd answers 0.4 s into the wait and
        # the notice is due after 0.1 s, however loaded the machine is.
        monkeypatch.setattr(PortProbe, "wait_until_answering", _REAL_WAIT)
        monkeypatch.setattr(PortProbe, "NOTICE_AFTER_SECONDS", 0.1)
        clock = _FakeClock()
        monkeypatch.setattr(port_module, "time", clock)

        def answers(_self: HealthProbe, _timeout: float) -> bool:
            return clock.monotonic() > 0.4

        monkeypatch.setattr(HealthProbe, "answers", answers)
        backend.install()
        result = runner.invoke(app, ["daemon", verb])
        assert result.exit_code == 0, result.output
        assert result.stderr.count("still waiting for biffd to answer /health") == 1

    def test_a_quick_start_prints_no_waiting_line(
        self, backend: FakeBackend, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(PortProbe, "wait_until_answering", _REAL_WAIT)

        def answers(_self: HealthProbe, _timeout: float) -> bool:
            return True

        monkeypatch.setattr(HealthProbe, "answers", answers)
        backend.install()
        result = runner.invoke(app, ["daemon", "start"])
        assert (result.exit_code, result.stderr) == (0, "")

    @pytest.mark.parametrize("verb", ["start", "stop", "restart"])
    def test_control_verbs_reach_the_supervisor(
        self, backend: FakeBackend, verb: str
    ) -> None:
        runner.invoke(app, ["daemon", "install"])
        result = runner.invoke(app, ["daemon", verb])
        assert (result.exit_code, backend.calls[-1]) == (0, verb), result.output

    def test_a_refused_restart_exits_1_and_names_the_log(
        self, home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        refusing = FakeBackend(home / "units" / "biffd.service", ok=False)
        refusing.config_path().parent.mkdir(parents=True)
        refusing.config_path().write_text("unit")
        host_has(monkeypatch, refusing)
        result = runner.invoke(app, ["daemon", "restart"])
        assert (result.exit_code, "biff.log" in result.output) == (1, True)

    @pytest.mark.parametrize("verb", ["start", "stop", "restart"])
    @pytest.mark.usefixtures("no_manager")
    def test_control_verbs_without_a_manager_fail(self, verb: str) -> None:
        result = runner.invoke(app, ["daemon", verb])
        assert result.exit_code == 3


class TestARefusedStartLeavesATrace:
    """A refusal is written to biff.log as well as printed."""

    @pytest.fixture
    def log(self, home: Path) -> Path:
        return home / ".punt-labs" / "biff" / "logs" / "biff.log"

    def refusals(self, log: Path) -> list[str]:
        return [line for line in log.read_text().splitlines() if "refused" in line]

    @pytest.mark.parametrize("verb", ["start", "restart", "install"])
    def test_one_warning_line_names_port_holder_and_command(
        self,
        backend: FakeBackend,
        monkeypatch: pytest.MonkeyPatch,
        log: Path,
        verb: str,
    ) -> None:
        port_is(monkeypatch, "foreign")
        port_holder(monkeypatch, Holder("python3", 4930))
        backend.install()
        result = runner.invoke(app, ["daemon", verb])
        (line,) = self.refusals(log)
        assert result.exit_code == 1
        assert [
            part
            for part in (
                "[WARNING]",
                str(RunDir.default().read_port()),
                "python3 (pid 4930)",
                f"biff daemon {verb}",
            )
            if part not in line
        ] == []

    def test_an_unnamed_holder_is_not_guessed_in_the_log(
        self,
        backend: FakeBackend,
        monkeypatch: pytest.MonkeyPatch,
        log: Path,
    ) -> None:
        port_is(monkeypatch, "foreign")
        port_holder(monkeypatch, None)
        backend.install()
        runner.invoke(app, ["daemon", "start"])
        (line,) = self.refusals(log)
        assert "pid" not in line

    def test_the_terminal_message_names_the_holder_too(
        self, backend: FakeBackend, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        port_is(monkeypatch, "foreign")
        port_holder(monkeypatch, Holder("python3", 4930))
        backend.install()
        result = runner.invoke(app, ["daemon", "start"])
        assert "held by python3 (pid 4930)" in result.stderr


class TestAStillStartingDaemon:
    """A slow start under load exits 4 with its own text, not 1 with a failure."""

    @pytest.fixture
    def starting(self, home: Path, monkeypatch: pytest.MonkeyPatch) -> PiddedBackend:
        backend = PiddedBackend(home / "units" / "biffd.service", pid=4242)
        host_has(monkeypatch, backend)
        port_answers(monkeypatch, answers=False)
        monkeypatch.setattr(PortProbe, "wait_until_answering", _REAL_WAIT)

        def silent(_self: HealthProbe, _timeout: float) -> bool:
            return False

        monkeypatch.setattr(HealthProbe, "answers", silent)
        monkeypatch.setenv("BIFF_DAEMON_HEALTH_WAIT", "0.5")
        log = home / ".punt-labs" / "biff" / "logs" / "biff.log"
        log.parent.mkdir(parents=True)
        log.write_text("biffd starting: version=1 pid=4242 port=8424\n")
        return backend

    def test_install_keeps_the_service_and_exits_4(
        self, starting: PiddedBackend
    ) -> None:
        result = runner.invoke(app, ["daemon", "install"])
        assert (result.exit_code, starting.config_path().exists()) == (4, True)

    @pytest.mark.usefixtures("starting")
    def test_install_says_it_is_running_not_crashed_on_stderr(self) -> None:
        result = runner.invoke(app, ["daemon", "install"])
        assert "it is running, not crashed" in result.stderr

    @pytest.mark.parametrize("verb", ["start", "restart"])
    def test_start_and_restart_exit_4(self, starting: PiddedBackend, verb: str) -> None:
        starting.install()
        result = runner.invoke(app, ["daemon", verb])
        assert (result.exit_code, "still starting" in result.stderr) == (4, True)


class TestDaemonStatus:
    def test_a_unit_that_is_not_loaded_says_so_on_the_unit_line(
        self, home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        unit = LoadedBackend(home / "units" / "biffd.service", loaded=False)
        host_has(monkeypatch, unit)
        unit.install()
        unit.stop()
        result = runner.invoke(app, ["daemon", "status"])
        assert f"unit: {unit.config_path()} (installed, not loaded)" in result.output

    def test_a_running_unit_is_never_called_not_loaded(
        self, home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # One snapshot decides: a job that is running is loaded, so the second
        # question is not asked and the two status lines cannot disagree.
        unit = LoadedBackend(home / "units" / "biffd.service", loaded=False)
        host_has(monkeypatch, unit)
        unit.install()
        result = runner.invoke(app, ["daemon", "status"])
        assert ("running: yes" in result.output, "not loaded" in result.output) == (
            True,
            False,
        )

    def test_a_loaded_unit_has_no_such_note(
        self, home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        unit = LoadedBackend(home / "units" / "biffd.service", loaded=True)
        host_has(monkeypatch, unit)
        unit.install()
        result = runner.invoke(app, ["daemon", "status"])
        assert "not loaded" not in result.output

    def test_a_loaded_unit_that_is_not_running_has_no_such_note(
        self, home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A job launchd holds but is not running (waiting for its next start) is
        # installed and loaded; only a job launchd has dropped is "not loaded".
        unit = LoadedBackend(home / "units" / "biffd.service", loaded=True)
        host_has(monkeypatch, unit)
        unit.install()
        unit.stop()
        result = runner.invoke(app, ["daemon", "status"])
        assert ("running: no" in result.output, "not loaded" in result.output) == (
            True,
            False,
        )

    def test_a_backend_with_no_notion_of_loading_has_no_such_note(
        self, backend: FakeBackend
    ) -> None:
        backend.install()
        result = runner.invoke(app, ["daemon", "status"])
        assert "not loaded" not in result.output

    def test_an_uninstalled_unit_is_not_called_installed_not_loaded(
        self, home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        unit = LoadedBackend(home / "units" / "biffd.service", loaded=False)
        host_has(monkeypatch, unit)
        result = runner.invoke(app, ["daemon", "status"])
        assert "not loaded" not in result.output

    @pytest.mark.usefixtures("backend")
    def test_not_installed(self) -> None:
        result = runner.invoke(app, ["daemon", "status"])
        assert (result.exit_code, "installed: no" in result.output) == (1, True)

    @pytest.mark.usefixtures("backend")
    def test_installed_and_running_reports_version_and_port(
        self, live_biffd: int
    ) -> None:
        runner.invoke(app, ["daemon", "install"])
        result = runner.invoke(app, ["daemon", "status"])
        assert result.exit_code == 0, result.output
        assert "installed: yes" in result.output
        assert "running: yes" in result.output
        assert f"port: {live_biffd}" in result.output
        assert "version: 9.9.9" in result.output
        assert "pid: 4321" in result.output

    @pytest.mark.usefixtures("home")
    def test_the_default_suite_cannot_reach_a_real_biffd(self) -> None:
        # Both probes status makes: the recorded-port default and the unit's port.
        assert RunDir.default().read_port() != DEFAULT_PORT
        patched = vars(lifecycle)["BIFFD_SPEC"]  # the name status reads at call time
        assert patched.health_port != BIFFD_SPEC.health_port

    @pytest.mark.usefixtures("backend")
    def test_a_stale_record_falls_back_to_the_units_port(self, unit_port: int) -> None:
        runner.invoke(app, ["daemon", "install"])
        RunDir.default().write_port(1)  # a crashed biffd's leftover record
        result = runner.invoke(app, ["daemon", "status"])
        assert f"port: {unit_port}" in result.output

    @pytest.mark.usefixtures("backend", "home")
    def test_installed_but_not_answering_exits_1(
        self,
    ) -> None:
        runner.invoke(app, ["daemon", "install"])
        RunDir.default().write_port(1)  # nothing listens on port 1
        result = runner.invoke(app, ["daemon", "status"])
        assert (result.exit_code, "health: not answering" in result.output) == (1, True)

    @pytest.mark.usefixtures("no_manager")
    def test_without_a_manager_status_says_so(self) -> None:
        result = runner.invoke(app, ["daemon", "status"])
        assert "service manager: none" in result.output


@pytest.mark.usefixtures("isolated_doctor")
class TestBiffInstall:
    """``biff install`` installs biffd's service after the home tree."""

    @pytest.fixture(autouse=True)
    def _cli_only(self, monkeypatch: pytest.MonkeyPatch) -> None:
        no_claude(monkeypatch)

    def test_install_installs_the_service(self, backend: FakeBackend) -> None:
        result = runner.invoke(app, ["install"])
        assert (result.exit_code, backend.calls) == (0, ["install"]), result.output

    @pytest.mark.usefixtures("backend")
    def test_install_says_the_service_is_running(self) -> None:
        result = runner.invoke(app, ["install"])
        assert "biffd running." in result.output

    @pytest.mark.usefixtures("no_manager")
    def test_install_without_a_manager_notes_the_autostart(self) -> None:
        result = runner.invoke(app, ["install"])
        assert (result.exit_code, "biff daemon serve" in result.output) == (0, True)

    @pytest.mark.usefixtures("backend")
    def test_install_reports_a_failed_service_install_and_exits_1(
        self, tmp_path: Path
    ) -> None:
        (tmp_path / ".local" / "bin" / "biffd").unlink()
        result = runner.invoke(app, ["install"])
        assert (result.exit_code, "Cannot find biffd" in result.output) == (1, True)

    def test_uninstall_removes_the_service(self, backend: FakeBackend) -> None:
        runner.invoke(app, ["install"])
        result = runner.invoke(app, ["uninstall"])
        assert (result.exit_code, backend.config_path().exists()) == (0, False)

    @pytest.mark.parametrize("failure", ["plugin", "doctor"])
    @pytest.mark.parametrize("existing", [True, False])
    def test_rollback_only_new_registration(
        self,
        backend: FakeBackend,
        monkeypatch: pytest.MonkeyPatch,
        failure: str,
        *,
        existing: bool,
    ) -> None:
        if existing:
            backend.install()
            backend.stop()
            backend.calls.clear()

        def fail(*_args: object, **_kwargs: object) -> None:
            raise RuntimeError(f"{failure} failed")

        if failure == "plugin":
            monkeypatch.setattr(HarnessInstall, "install", fail)
        else:
            monkeypatch.setattr(AdminCommands, "diagnose", fail)
        result = runner.invoke(app, ["install"])
        assert result.exit_code == 1 and f"{failure} failed" in result.output
        assert backend.config_path().exists() == existing
        assert backend.calls == (["install"] if existing else ["install", "uninstall"])

    @pytest.mark.parametrize("state", ["active", "loaded", "replaced"])
    def test_rollback_leaves_external_service(
        self, home: Path, monkeypatch: pytest.MonkeyPatch, state: str
    ) -> None:
        path = home / "biffd.service"
        backend = LoadedBackend(path, loaded=state == "loaded")
        if state == "active":
            backend.start()
        host_has(monkeypatch, backend)

        def fail(*_args: object, **_kwargs: object) -> None:
            if state == "replaced":
                path.write_text("external")
            raise RuntimeError("doctor failed")

        monkeypatch.setattr(AdminCommands, "diagnose", fail)
        result = runner.invoke(app, ["install"])
        assert result.exit_code == 1 and "doctor failed" in result.output
        assert "uninstall" not in backend.calls
        if state == "replaced":
            assert path.read_text() == "external"
        else:
            assert not path.exists()

    def test_failed_owned_removal_retains_service(
        self, backend: FakeBackend, home: Path
    ) -> None:
        backend.install()
        receipt = home / ".punt-labs/biff/plugins/pi.json"
        receipt.parent.mkdir(parents=True)
        receipt.write_text("{}")
        result = runner.invoke(app, ["uninstall"])
        assert result.exit_code == 1 and "retry biff uninstall" in result.output
        assert backend.calls == ["install"]
        assert backend.config_path().exists()

    def test_rollback_failure_reports_both_errors(
        self, home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        host_has(monkeypatch, FailingUninstall(home / "biffd.service"))

        def fail(_self: HarnessInstall) -> None:
            raise RuntimeError("plugin failure")

        monkeypatch.setattr(HarnessInstall, "install", fail)
        result = runner.invoke(app, ["install"])
        assert result.exit_code == 1
        assert "plugin failure" in result.output
        assert "systemctl refused" in result.output
        assert "retry biff daemon uninstall" in result.output

    def test_symlinked_registration_is_not_replaced(
        self, backend: FakeBackend, home: Path
    ) -> None:
        target = home / "external"
        target.write_text("externally managed")
        path = backend.config_path()
        path.parent.mkdir()
        path.symlink_to(target)
        result = runner.invoke(app, ["install"])
        assert result.exit_code == 1
        assert path.is_symlink()
        assert target.read_text() == "externally managed"
        assert backend.calls == []


class TestStatusNamesWhatItCannotShow:
    @pytest.mark.usefixtures("backend", "live_biffd")
    def test_relay_connections_and_clients_are_reported_as_not_yet_available(
        self,
    ) -> None:
        runner.invoke(app, ["daemon", "install"])
        result = runner.invoke(app, ["daemon", "status"])
        assert "relay connections: not reported by biffd yet" in result.output
        assert "attached clients: not reported by biffd yet" in result.output


@pytest.mark.usefixtures("isolated_doctor")
class TestHostFailuresAreOutcomesNotTracebacks:
    @pytest.mark.parametrize(
        "error",
        [
            subprocess.TimeoutExpired("systemctl", 30),
            PermissionError("cannot write unit"),
            FileNotFoundError("systemctl"),
        ],
        ids=["hung", "unwritable", "missing"],
    )
    def test_a_raising_supervisor_fails_the_command_cleanly(
        self, home: Path, monkeypatch: pytest.MonkeyPatch, error: BaseException
    ) -> None:
        host_has(monkeypatch, RaisingBackend(home / "u.service", error))
        result = runner.invoke(app, ["daemon", "install"])
        assert result.exit_code == 1
        assert isinstance(result.exception, SystemExit)

    def test_biff_install_still_installs_the_plugin_step_when_the_service_raises(
        self, home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        no_claude(monkeypatch)
        host_has(
            monkeypatch,
            RaisingBackend(
                home / "u.service", subprocess.TimeoutExpired("systemctl", 30)
            ),
        )
        result = runner.invoke(app, ["install"])
        assert (result.exit_code, "Installed (CLI-only)" in result.output) == (1, True)

    def test_biff_uninstall_exits_1_when_the_service_raises(
        self, home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        no_claude(monkeypatch)
        host_has(
            monkeypatch, RaisingBackend(home / "u.service", PermissionError("denied"))
        )
        result = runner.invoke(app, ["uninstall"])
        assert result.exit_code == 1
        assert isinstance(result.exception, SystemExit)


@pytest.mark.usefixtures("isolated_doctor")
class TestAnUnreachableManagerIsNotAbsent:
    REASON = "systemctl --user show-environment failed: Failed to connect to bus"

    @pytest.mark.usefixtures("home")
    def test_install_says_why_on_stderr_and_still_exits_0(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        no_claude(monkeypatch)
        host_unreachable(monkeypatch, self.REASON)
        result = runner.invoke(app, ["install"])
        assert result.exit_code == 0
        assert "Failed to connect to bus" in result.stderr

    @pytest.mark.usefixtures("home")
    def test_the_daemon_command_exits_3_with_the_reason(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        host_unreachable(monkeypatch, self.REASON)
        result = runner.invoke(app, ["daemon", "install"])
        assert (result.exit_code, "Failed to connect to bus" in result.output) == (
            3,
            True,
        )

    @pytest.mark.usefixtures("no_manager")
    def test_an_absent_manager_carries_no_reason(self) -> None:
        result = runner.invoke(app, ["daemon", "install"])
        assert "show-environment" not in result.output


class TestUninstallWhereTheManagerCannotBeReached:
    def test_a_leftover_unit_is_a_failure_that_names_the_command(
        self, home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        unit = home / ".config" / "systemd" / "user" / "biffd.service"
        host_unreachable(monkeypatch, "Failed to connect to bus")
        leftover_is(monkeypatch, unit)
        result = runner.invoke(app, ["daemon", "uninstall"])
        assert result.exit_code == 1
        assert str(unit) in result.output
        assert "Failed to connect to bus" in result.output
        assert "biff daemon uninstall" in result.output

    def test_biff_uninstall_fails_too(
        self, home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        no_claude(monkeypatch)
        host_unreachable(monkeypatch, "bus is down")
        leftover_is(monkeypatch, home / "biffd.service")
        assert runner.invoke(app, ["uninstall"]).exit_code == 1

    @pytest.mark.usefixtures("home")
    def test_nothing_installed_is_success(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        host_unreachable(monkeypatch, "bus is down")
        assert runner.invoke(app, ["daemon", "uninstall"]).exit_code == 0
