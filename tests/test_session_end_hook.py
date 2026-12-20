"""Behavioral tests for ``plugin/hooks/session-end.sh``.

The SessionEnd dispatcher sends the payload to biffd through
``mcp-proxy --config biff --profile-version 1 --hook session-end``.
A slow relay can delay cleanup.
Claude Code cancels any SessionEnd hook still
running when it tears the process down and prints "Hook cancelled", so the
dispatcher must detach that call and return at once rather than block on it.

These tests run the real script under a temporary ``PATH`` carrying a
deliberately slow ``mcp-proxy`` stub, against a real enabled git repo, and
assert the parent returns promptly while the detached call still fires.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path

from biff.claude_code.hook_daemon import DEADLINE_SECONDS
from tests.test_plugins.hook_proxy import proxy_path

_HOOK = Path(__file__).resolve().parent.parent / "plugin" / "hooks" / "session-end.sh"

# The stub sleeps this long. It is well above the parent's acceptable return
# time but short enough to keep the suite fast. The parent must return in a
# small fraction of it; a blocking (undetached) parent would take at least
# this long.
_STUB_SLEEP = 3.0
_PARENT_BUDGET = 1.5


def _git(repo: Path, *args: str) -> None:
    subprocess.run(  # noqa: S603
        ["git", "-C", str(repo), *args],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    )


def _enabled_repo(tmp_path: Path) -> Path:
    """A real git repo with the committed ``.punt-labs/biff/enabled`` marker."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "test@example.com")
    _git(tmp_path, "config", "user.name", "Test")
    marker_dir = tmp_path / ".punt-labs" / "biff"
    marker_dir.mkdir(parents=True)
    (marker_dir / "enabled").write_text("")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "enable biff")
    return tmp_path


def _slow_proxy_on_path(bin_dir: Path, *, sentinel: Path) -> dict[str, str]:
    """Create a slow ``mcp-proxy`` stub in *bin_dir*; return an env with it first.

    The stub records that it ran (touches *sentinel*) after sleeping, so a
    test can prove the detached call still fires even though the parent has
    already returned.
    """
    bin_dir.mkdir(parents=True, exist_ok=True)
    stub = bin_dir / "mcp-proxy"
    stub.write_text(
        "#!/usr/bin/env bash\n"
        '[[ "$*" == "--config biff --profile-version 1 --hook session-end" ]]||exit 1\n'
        f'sleep {_STUB_SLEEP}\ntouch "{sentinel}"\n'
    )
    stub.chmod(0o755)
    env = dict(os.environ)
    env["PATH"] = f"{bin_dir}{os.pathsep}{env['PATH']}"
    # A throwaway HOME: the operator's ~/.punt-hooks-kill must not change results.
    env["HOME"] = str(bin_dir.parent / "home")
    return env


def _run_hook(repo: Path, env: dict[str, str], payload: str = "") -> float:
    """Run session-end.sh from *repo*; return the parent's wall-clock seconds."""
    start = time.monotonic()
    # Run the script by its own shebang (it is executable) rather than via a
    # partial "bash" path (ruff S607); _HOOK is an absolute path.
    subprocess.run(  # noqa: S603
        [str(_HOOK)],
        cwd=str(repo),
        env=env,
        input=payload,
        capture_output=True,
        text=True,
        timeout=_STUB_SLEEP * 3,
    )
    return time.monotonic() - start


def _payload_recording_proxy_on_path(bin_dir: Path, *, record: Path) -> dict[str, str]:
    """Create a ``mcp-proxy`` stub that copies its stdin to *record*.

    The copy is renamed into place, so *record* exists only once it is whole: a
    test that waits for it never reads a file the stub has created but not filled.
    """
    bin_dir.mkdir(parents=True, exist_ok=True)
    stub = bin_dir / "mcp-proxy"
    stub.write_text(
        "#!/usr/bin/env bash\n"
        '[[ "$*" == "--config biff --profile-version 1 --hook session-end" ]]||exit 1\n'
        f'cat > "{record}.part"\nmv "{record}.part" "{record}"\n'
    )
    stub.chmod(0o755)
    env = dict(os.environ)
    env["PATH"] = f"{bin_dir}{os.pathsep}{env['PATH']}"
    env["HOME"] = str(bin_dir.parent / "home")
    return env


class TestSessionEndKeepsItsOwnBudget:
    """The script's kill limit must outlast the call's own deadline."""

    def test_the_limit_outlasts_the_calls_budget(self) -> None:

        limits = {
            int(n)
            for n in re.findall(
                r"_BIFF_TIMEOUT=\((?:g?timeout) (\d+)\)", _HOOK.read_text()
            )
        }

        assert limits, "session-end.sh sets no timeout for the detached call"
        assert min(limits) > DEADLINE_SECONDS


class TestSessionEndPassesThePayload:
    """The detached call learns which session ended from the hook payload."""

    def test_the_payload_reaches_the_detached_call(self, tmp_path: Path) -> None:
        repo = _enabled_repo(tmp_path / "repo")
        record = tmp_path / "payload.json"
        env = _payload_recording_proxy_on_path(tmp_path / "bin", record=record)
        payload = '{"session_id": "sess-1", "reason": "clear"}\n\n'

        _run_hook(repo, env, payload)

        deadline = time.monotonic() + _STUB_SLEEP
        while time.monotonic() < deadline and not record.exists():
            time.sleep(0.05)
        assert record.read_text() == payload

    def test_a_payload_that_never_ends_does_not_hold_the_exit(
        self, tmp_path: Path
    ) -> None:
        repo = _enabled_repo(tmp_path / "repo")
        env = _slow_proxy_on_path(tmp_path / "bin", sentinel=tmp_path / "ran")

        start = time.monotonic()
        with subprocess.Popen(  # noqa: S603
            [str(_HOOK)],
            cwd=str(repo),
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ) as proc:
            proc.wait(timeout=_STUB_SLEEP * 3)
            elapsed = time.monotonic() - start

        assert elapsed < _PARENT_BUDGET + 1.0


class TestSessionEndDetaches:
    """The dispatcher must not block the exit on the relay call."""

    def test_parent_returns_before_slow_hook_finishes(self, tmp_path: Path) -> None:
        """The script returns well before the slow proxy stub completes."""
        repo = _enabled_repo(tmp_path / "repo")
        sentinel = tmp_path / "ran"
        env = _slow_proxy_on_path(tmp_path / "bin", sentinel=sentinel)

        elapsed = _run_hook(repo, env)

        assert elapsed < _PARENT_BUDGET, (
            f"session-end.sh blocked for {elapsed:.2f}s on the relay call; "
            f"it must detach and return under {_PARENT_BUDGET}s (#471)"
        )

    def test_detached_call_still_fires(self, tmp_path: Path) -> None:
        """Detaching must not drop the call — the stub still runs in the background."""
        repo = _enabled_repo(tmp_path / "repo")
        sentinel = tmp_path / "ran"
        env = _slow_proxy_on_path(tmp_path / "bin", sentinel=sentinel)

        _run_hook(repo, env)
        # The parent has returned; the detached stub is still sleeping. Wait
        # out its sleep plus a margin and confirm it actually executed.
        deadline = time.monotonic() + _STUB_SLEEP * 2
        while time.monotonic() < deadline:
            if sentinel.exists():
                break
            time.sleep(0.05)
        assert sentinel.exists(), (
            "the detached proxy call never ran — detaching dropped the "
            "session-end relay call entirely"
        )


class TestSessionEndObservability:
    """A failed detached cleanup must still leave a breadcrumb."""

    def test_failed_detached_call_is_logged(self, tmp_path: Path) -> None:
        """The child records a cleanup failure despite stderr being discarded."""
        repo = _enabled_repo(tmp_path / "repo")
        home = tmp_path / "home"
        # Disable after opening. The daemon must consult the saved handle,
        # which is a directory here, so the read raises before any network I/O.
        (repo / ".punt-labs/biff/enabled").unlink()
        (home / ".punt-labs/biff/sessions/private-session/handle").mkdir(parents=True)
        env = {**os.environ, "HOME": str(home), "PATH": proxy_path(home)}
        payload = json.dumps({"session_id": "private-session", "cwd": str(repo)})
        _run_hook(repo, env, payload)

        log = home / ".punt-labs" / "biff" / "logs" / "biff.log"
        deadline = time.monotonic() + _STUB_SLEEP
        while time.monotonic() < deadline:
            if log.exists() and "Session cleanup failed" in log.read_text():
                break
            time.sleep(0.05)
        assert log.exists(), "the detached child left no durable diagnostic"
        diagnostics = log.read_text()
        assert "Starting session cleanup: pid=" in diagnostics
        assert "Session cleanup failed: pid=" in diagnostics
        assert "error=IsADirectoryError" in diagnostics
        assert "at biff.client.session_handle.read:" in diagnostics
        assert "private-session" not in diagnostics
        assert not (home / ".punt-labs" / "biff" / "hook-errors.log").exists()


class TestSessionEndGatesUnchanged:
    """Detaching must not weaken the no-op gates (tool-enable-disable.md)."""

    def test_no_marker_is_noop_and_fast(self, tmp_path: Path) -> None:
        """A repo without the enabled marker never calls the proxy."""
        repo = tmp_path / "repo"
        repo.mkdir()
        _git(repo, "init", "-q")
        _git(repo, "config", "user.email", "test@example.com")
        _git(repo, "config", "user.name", "Test")
        _git(repo, "commit", "-q", "--allow-empty", "-m", "no marker")
        sentinel = tmp_path / "ran"
        env = _slow_proxy_on_path(tmp_path / "bin", sentinel=sentinel)

        elapsed = _run_hook(repo, env)

        assert elapsed < _PARENT_BUDGET
        time.sleep(_STUB_SLEEP + 0.5)
        assert not sentinel.exists(), (
            "mcp-proxy ran despite no enabled marker — the gate was bypassed"
        )

    def test_disabled_checkout_dispatches_daemon_cleanup(self, tmp_path: Path) -> None:
        repo = _enabled_repo(tmp_path / "repo")
        disabled = repo / ".punt-labs" / "local" / "biff" / "disabled"
        disabled.parent.mkdir(parents=True)
        disabled.touch()
        record = tmp_path / "payload.json"
        env = _payload_recording_proxy_on_path(tmp_path / "bin", record=record)
        handle = Path(env["HOME"]) / ".punt-labs/biff/sessions/sess-1/handle"
        handle.parent.mkdir(parents=True)
        handle.write_text("stored-handle")
        payload = '{"session_id": "sess-1", "reason": "clear"}'

        _run_hook(repo, env, payload)

        deadline = time.monotonic() + _STUB_SLEEP
        while time.monotonic() < deadline and not record.exists():
            time.sleep(0.05)
        assert record.read_text() == payload
