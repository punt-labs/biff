"""Real-subprocess regression tests for SIGTERM/SIGINT/SIGHUP handling.

The signal handler in ``_active_lifespan`` writes a cleanup sentinel and
must then actually terminate the process.  ``signal.signal()`` replaces the
platform's default terminate disposition, so a handler that merely returns
leaves the process running forever -- ``kill <pid>`` would do nothing but
touch a file.

Only a real subprocess receiving a real OS signal can catch that.  Calling
``_signal_handler`` directly, in-process, proves nothing: the failure mode
under test is a handler that *returns* and leaves the process alive, and an
in-process call has no process lifetime to observe.
"""

from __future__ import annotations

import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Generator
from pathlib import Path
from typing import NamedTuple

import pytest

from biff._stdlib import get_repo_slug, sanitize_repo_name

pytestmark = pytest.mark.subprocess

_REPO_ROOT = Path(__file__).resolve().parents[2]
_STARTUP_MARKER = "biff.server.app: Visible repos:"
_STARTUP_TIMEOUT = 15.0
_GRACE_PERIOD = 5.0

# The running server resolves its own sanitized repo name the same way
# (config.py's ``_load_base_config``: ``get_repo_slug`` falls back to the
# repo directory name) -- computing it here instead of hardcoding a
# literal keeps this test passing on forks and renamed remotes.
_REPO_NAME = sanitize_repo_name(get_repo_slug(_REPO_ROOT) or _REPO_ROOT.name)


def _sentinel_dir(home: Path) -> Path:
    """Sentinel directory the running server writes to under isolated HOME."""
    return home / ".punt-labs" / "biff" / "sentinels" / _REPO_NAME


def _start_stderr_pump(proc: subprocess.Popen[str]) -> queue.Queue[str | None]:
    """Start a background thread draining ``proc.stderr`` into a queue.

    Reading stderr must happen off the main thread so a hung child
    process can never block the caller.  Returning the queue (rather than
    consuming it entirely here) lets callers keep draining it after
    startup, to capture stderr lines emitted later -- e.g. the
    async-signal-safe cleanup diagnostics written during signal handling.
    """
    assert proc.stderr is not None
    lines: queue.Queue[str | None] = queue.Queue()

    def _pump() -> None:
        assert proc.stderr is not None
        for line in proc.stderr:
            lines.put(line)
        lines.put(None)

    threading.Thread(target=_pump, daemon=True).start()
    return lines


def _wait_for_startup(proc: subprocess.Popen[str], diagnostics: Path) -> None:
    """Wait for the durable diagnostic written after signal registration."""
    deadline = time.monotonic() + _STARTUP_TIMEOUT
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise AssertionError(
                f"server exited during startup with code {proc.returncode}"
            )
        if diagnostics.exists() and _STARTUP_MARKER in diagnostics.read_text():
            return
        time.sleep(0.05)
    raise AssertionError(f"server did not start within {_STARTUP_TIMEOUT}s")


def _drain_stderr(lines: queue.Queue[str | None], timeout: float = 2.0) -> str:
    """Collect stderr lines queued after the process has exited.

    Call after :func:`_wait_for_exit` -- stderr closes when the process
    does, at which point the pump thread enqueues a final ``None``
    sentinel and stops, so this drains exactly what remains.
    """
    collected: list[str] = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            line = lines.get(timeout=max(deadline - time.monotonic(), 0))
        except queue.Empty:
            break
        if line is None:
            break
        collected.append(line)
    return "".join(collected)


def _wait_for_exit(proc: subprocess.Popen[str], grace: float = _GRACE_PERIOD) -> int:
    """Poll for process exit, raising if it survives the grace period."""
    deadline = time.monotonic() + grace
    while time.monotonic() < deadline:
        code = proc.poll()
        if code is not None:
            return code
        time.sleep(0.05)
    raise AssertionError(
        f"process {proc.pid} survived {grace}s grace period after signal"
    )


class ActiveServer(NamedTuple):
    """A running, non-dormant ``biff mcp`` subprocess under test."""

    proc: subprocess.Popen[str]
    home: Path
    stderr_lines: queue.Queue[str | None]


@pytest.fixture(params=[True])
def active_server(
    tmp_path: Path, request: pytest.FixtureRequest
) -> Generator[ActiveServer]:
    """Spawn a real, non-dormant ``biff mcp`` subprocess.

    Isolated HOME redirects ``biff_data_dir()`` (``~/.punt-labs/biff``) so
    the sentinel/active-session files this test asserts on never touch the
    operator's real data.  cwd=_REPO_ROOT so ``is_enabled()`` sees this
    repo's committed ``.punt-labs/biff/enabled`` marker -- signal handlers
    are registered only in the *active* (non-dormant) lifespan, so a
    dormant server would prove nothing about the defect.
    """
    home = tmp_path / "home"
    home.mkdir()
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    env = dict(os.environ)
    env["HOME"] = str(home)
    env.pop("CLAUDE_CODE_SESSION_ID", None)
    # The in-process server is under test, and the daemon transport refuses
    # --data-dir.  Remove with the in-process transport.
    env["BIFF_MCP_TRANSPORT"] = "inprocess"
    # tmp_path's leaf directory name is unique per test invocation
    # (pytest appends a numeric suffix per parametrize case), so it
    # doubles as a collision-free username for this run.
    user = f"sigtest-{tmp_path.name}".lower()
    proc = subprocess.Popen(  # noqa: S603
        [
            sys.executable,
            "-m",
            "biff",
            "mcp",
            *(["--user", user] if request.param else []),
            "--data-dir",
            str(data_dir),
            "--relay-url",
            "",
        ],
        cwd=_REPO_ROOT,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    lines = _start_stderr_pump(proc)
    try:
        _wait_for_startup(proc, home / ".punt-labs" / "biff" / "logs" / "biff.log")
        yield ActiveServer(proc, home, lines)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


_BIND_MESSAGES = (
    {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "signal-test", "version": "0"},
        },
    },
    {"jsonrpc": "2.0", "method": "notifications/initialized"},
    {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {
            "name": "plan",
            "arguments": {
                "message": "signal test",
                "_caller": {"session_id": "signal-test", "agent_id": "1"},
            },
        },
    },
)


@pytest.fixture
def bound_server(active_server: ActiveServer) -> ActiveServer:
    """An active server whose first stamped call has bound it to a session.

    An unbound server owns no session key, so it writes no sentinel; the
    signal tests below need a bound one.  Binding is observable as the
    unread-status file appearing under the session's routing id.
    """
    proc = active_server.proc
    assert proc.stdin is not None
    for message in _BIND_MESSAGES:
        proc.stdin.write(json.dumps(message) + "\n")
    proc.stdin.flush()
    _wait_for_unread_json(active_server.home)
    return active_server


def test_stdio_eof_records_completed_shutdown(active_server: ActiveServer) -> None:
    """Closing stdin after the MCP handshake exits cleanly with one stop record."""
    proc, home, stderr_lines = active_server
    assert proc.stdin is not None
    assert proc.stdout is not None
    responses: queue.Queue[str | None] = queue.Queue()

    def pump_stdout() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            responses.put(line)
        responses.put(None)

    def response(request_id: int) -> dict[str, object]:
        deadline = time.monotonic() + _STARTUP_TIMEOUT
        while time.monotonic() < deadline:
            line = responses.get(timeout=max(deadline - time.monotonic(), 0))
            assert line is not None, "server closed stdout before responding"
            message: dict[str, object] = json.loads(line)
            if message.get("id") == request_id:
                assert "error" not in message, message
                return message
        raise AssertionError(f"no response to request {request_id}")

    threading.Thread(target=pump_stdout, daemon=True).start()
    proc.stdin.write(json.dumps(_BIND_MESSAGES[0]) + "\n")
    proc.stdin.flush()
    assert "result" in response(1)
    proc.stdin.write(json.dumps(_BIND_MESSAGES[1]) + "\n")
    proc.stdin.write(
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}) + "\n"
    )
    proc.stdin.flush()
    result = response(2)["result"]
    assert isinstance(result, dict)
    assert result["tools"]

    proc.stdin.close()
    assert proc.wait(timeout=_STARTUP_TIMEOUT) == 0, _drain_stderr(stderr_lines)
    log = home / ".punt-labs" / "biff" / "logs" / "biff.log"
    completed = [
        line
        for line in log.read_text().splitlines()
        if "stdio MCP shutdown outcome=completed" in line
    ]
    assert len(completed) == 1
    assert completed[0].endswith(
        "[INFO] biff.server.transport_runtime: stdio MCP shutdown outcome=completed"
    )
    assert log.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize(
    "sig", [signal.SIGTERM, signal.SIGINT, signal.SIGHUP], ids=lambda s: s.name
)
class TestSignalTerminatesProcess:
    """SIGTERM, SIGINT, and SIGHUP each terminate the server after cleanup."""

    def test_process_exits_and_sentinel_precedes_exit(
        self, bound_server: ActiveServer, sig: signal.Signals
    ) -> None:
        """Sending *sig* to a real subprocess ends it and leaves a sentinel.

        The sentinel assertion proves cleanup ran -- rather than the process
        vanishing via an abrupt exit that skips it -- and the exit-code
        assertion proves the signal terminated it, not the OS default action
        firing before our handler ran (which would also leave no sentinel).
        """
        proc, home, _stderr_lines = bound_server
        os.kill(proc.pid, sig)
        exit_code = _wait_for_exit(proc)

        # Restoring the default disposition and re-delivering the signal to
        # ourselves (see the handler) makes the OS terminate the process, so
        # Python reports the standard "killed by signal N" code: -N.
        assert exit_code == -sig.value, (
            f"expected termination by {sig.name} (exit code {-sig.value}), "
            f"got {exit_code}"
        )

        sentinels = list(_sentinel_dir(home).glob("*"))
        assert sentinels, "signal handler did not write its cleanup sentinel"


class TestSignalSurvivesCleanupFailure:
    """A failing cleanup step must not stop the handler from terminating."""

    def test_survives_sentinel_write_failure(self, bound_server: ActiveServer) -> None:
        """The handler must still exit when its first cleanup step raises.

        Makes the repo's sentinel directory read-only so ``_write_sentinel``
        raises ``PermissionError`` (an ``OSError``) instead of succeeding.
        The process must still terminate within the grace period -- the
        handler's async-signal-safe ``os.write(2, ...)`` failure report
        must not block the way a ``logger.warning()`` call could, which
        would reintroduce the exact hang this handler exists to prevent.
        No sentinel appearing proves the failure was genuinely hit, not
        silently skipped, and the stderr assertion below proves the
        diagnostic ``os.write(2, ...)`` itself actually fired -- the exit
        code alone would also pass if that write were silently dropped.
        """
        proc, home, stderr_lines = bound_server
        sentinel_dir = _sentinel_dir(home)
        # The server creates it at startup, to watch it; read-only, a file
        # cannot be created in it.
        sentinel_dir.mkdir(parents=True, exist_ok=True)
        sentinel_dir.chmod(0o500)
        try:
            os.kill(proc.pid, signal.SIGTERM)
            exit_code = _wait_for_exit(proc)
        finally:
            sentinel_dir.chmod(0o700)

        assert exit_code == -signal.SIGTERM.value, (
            f"expected termination by SIGTERM despite a failing cleanup "
            f"step, got exit code {exit_code}"
        )
        assert not [p for p in sentinel_dir.iterdir() if p.is_file()], (
            "no sentinel should exist -- its creation must have failed for "
            "this test to prove anything"
        )

        stderr = _drain_stderr(stderr_lines)
        assert "biff: signal cleanup: sentinel write failed" in stderr, (
            f"handler did not report the sentinel-write failure: {stderr!r}"
        )


def _unread_dir(home: Path) -> Path:
    """Unread-status directory under the isolated ``HOME``.

    Mirrors ``biff.plugins.claude_code.statusline.UNREAD_DIR``.
    """
    return home / ".punt-labs" / "biff" / "unread"


def _wait_for_unread_json(home: Path, timeout: float = _STARTUP_TIMEOUT) -> Path:
    """Poll for the server's first-tick unread-status JSON to appear.

    ``poll_inbox`` forces an initial write on its first tick, so this
    should appear shortly after startup -- but on a slow CI box the
    poller's first tick can lag past the stdio-startup marker this
    fixture already waited for.
    """
    deadline = time.monotonic() + timeout
    unread_dir = _unread_dir(home)
    while time.monotonic() < deadline:
        found = list(unread_dir.glob("*.json"))
        if found:
            return found[0]
        time.sleep(0.05)
    raise AssertionError(f"no unread-status JSON appeared under {unread_dir}")


@pytest.mark.parametrize(
    "sig", [signal.SIGTERM, signal.SIGINT, signal.SIGHUP], ids=lambda s: s.name
)
class TestSignalRemovesUnreadFiles:
    """Remove unread JSON and nudge sidecars on caught termination signals.

    A reused PID must not inherit a sidecar whose matching count suppresses the
    new session's first nudge. Signal and normal lifespan cleanup both remove it.
    """

    def test_unread_files_removed_after_signal(
        self, bound_server: ActiveServer, sig: signal.Signals
    ) -> None:
        proc, home, _stderr_lines = bound_server
        unread_json = _wait_for_unread_json(home)
        # Simulate a prior nudge having already recorded state for this
        # session -- the sidecar unread-nudge.sh itself would have
        # written, which the server never creates on its own.
        nudged = unread_json.with_suffix(".nudged")
        nudged.write_text("12345:1")

        os.kill(proc.pid, sig)
        _wait_for_exit(proc)

        assert not unread_json.exists(), (
            "unread-status JSON should be removed by signal cleanup"
        )
        assert not nudged.exists(), (
            "the .nudged sidecar should be removed alongside the JSON"
        )


class TestUnboundServerSignal:
    """A signal before any call declared a session still terminates, cleanly."""

    @pytest.mark.parametrize("active_server", [False], indirect=True)
    def test_unbound_server_exits_and_writes_no_sentinel(
        self, active_server: ActiveServer
    ) -> None:
        proc, home, _stderr_lines = active_server
        os.kill(proc.pid, signal.SIGTERM)
        exit_code = _wait_for_exit(proc)

        assert exit_code == -signal.SIGTERM.value
        assert not _sentinel_dir(home).exists(), (
            "an unbound server has no session key to leave a sentinel for"
        )
