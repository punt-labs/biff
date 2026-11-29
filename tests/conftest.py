"""Shared test fixtures for biff."""

from __future__ import annotations

import itertools
import logging
import os
import shutil
import socket
import subprocess
import time
import uuid
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import patch

import psutil
import pytest

from biff.client.host import HostConnector
from tests._session_reset import reset_session
from tests.test_supervision.patching import host_has
from tools.test_quarantine import (
    pytest_collection_modifyitems as pytest_collection_modifyitems,
)

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture(autouse=True)
def _restore_logging() -> Iterator[None]:  # pyright: ignore[reportUnusedFunction]
    """Undo what a test's in-process ``biff`` command did to the logging tree.

    ``biff mcp`` and ``biff serve`` configure the ``biff`` logger (level and
    handlers) through ``configure_logging``; run in-process by ``CliRunner`` that
    left INFO enabled on ``biff.*`` for every later test, so a test that expected
    INFO to be dropped passed or failed by file order.
    """
    loggers = [
        logging.getLogger(),
        *(
            logger
            for logger in logging.root.manager.loggerDict.values()
            if isinstance(logger, logging.Logger)
        ),
    ]
    saved = [
        (logger, logger.level, logger.handlers[:], logger.propagate, logger.disabled)
        for logger in loggers
    ]
    yield
    for logger, level, handlers, propagate, disabled in saved:
        logger.handlers[:] = handlers
        logger.setLevel(level)
        logger.propagate = propagate
        logger.disabled = disabled


@pytest.fixture(autouse=True, name="_disable_usage_capture")
def disable_usage_capture(monkeypatch: pytest.MonkeyPatch) -> None:
    """Never write usage to the operator's store from ordinary tests."""
    monkeypatch.setenv("PUNT_TELEMETRY", "off")


@pytest.fixture(autouse=True)
def _no_real_service_manager(  # pyright: ignore[reportUnusedFunction]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Never let a test register a unit with the developer's systemd or launchd.

    ``biff install`` and the ``biff daemon`` commands act on whatever
    ``ServiceHost`` finds; with none, they report the host as manager-less.
    A test that needs a manager patches ``ServiceHost.backend`` itself.
    """
    host_has(monkeypatch, None)


_AMBIENT_GIT_REPOSITORY = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_PREFIX",
)


@pytest.fixture(autouse=True)
def _confine_git_walk(  # pyright: ignore[reportUnusedFunction]
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stop ``git`` from climbing out of the test's tmp_path into the real repo.

    ``TMPDIR`` points inside the biff repo, so any code that shells out to git
    (e.g. ``git_hooks.resolve_hooks_dir`` via ``enable``/``install``) would
    otherwise walk up and resolve a bare tmp_path to the project's own
    ``.git`` -- reading or even writing the real hooks. The ceiling must be
    tmp_path's *parent*, not tmp_path: git deliberately does not exclude the
    starting directory itself, so a ceiling equal to the cwd is ignored.
    """
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    # A developer's global ``core.hooksPath`` would make every test repo share
    # (and enable/disable tests rewrite) the real hooks directory.
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", os.devnull)
    # Git hooks export the caller's repository (a linked worktree's absolute
    # GIT_INDEX_FILE under pre-commit); a test repo's ``git add`` would
    # otherwise rewrite the developer's index.
    for name in _AMBIENT_GIT_REPOSITORY:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def _clear_claude_session_env(  # pyright: ignore[reportUnusedFunction]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Strip ``CLAUDE_PID`` so tests run under Claude Code itself don't leak
    the real running process's PID into the stamping hook's main-agent id
    (``caller_stamp.main_agent_id``). Tests
    that want to exercise the env-var path set it explicitly via
    ``monkeypatch.setenv``.

    Deliberately suite-wide, not scoped to ``test_session_id.py``: this also
    reaches subprocess-tier tests that spawn a real ``biff mcp`` process
    (``subprocess.Popen`` inherits the parent's stripped environment). If a
    second consumer of ``CLAUDE_PID`` is ever added, its tests inherit this
    stripping by default too -- that is the point, not an oversight, so a
    future author debugging a missing env var in an unrelated test should
    look here first.
    """
    monkeypatch.delenv("CLAUDE_PID", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)


# Product settings biff reads from the environment. A developer or VM that
# sets one (a blueprint exporting BIFF_RELAY_URL for the hosted relay) must
# not change what the default suite tests; BIFF_TEST_* (opt-in hosted tiers)
# and BIFF_RELAY_IMAGE (release image under test) are test inputs, kept.
_AMBIENT_BIFF_SETTINGS = (
    "BIFF_ATTESTATION_HOURS",
    "BIFF_CHANNEL_MODE",
    "BIFF_DAEMON_HEALTH_WAIT",
    "BIFF_MCP_TRANSPORT",
    "BIFF_OWNER",
    "BIFF_USER",
    "BIFF_RELAY_NKEYS_SEED",
    "BIFF_RELAY_TLS_HANDSHAKE_FIRST",
    "BIFF_RELAY_TOKEN",
    "BIFF_RELAY_URL",
    "BIFF_RELAY_USER_CREDENTIALS",
    "BIFF_SESSION",
    "BIFF_TELEMETRY",
)


def strip_ambient_biff_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient biff setting for the rest of the test."""
    for name in _AMBIENT_BIFF_SETTINGS:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def _no_ambient_biff_settings(  # pyright: ignore[reportUnusedFunction]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Strip biff's own settings so every test starts from the defaults."""
    strip_ambient_biff_settings(monkeypatch)


@pytest.fixture(autouse=True)
def _no_biffd_start(  # pyright: ignore[reportUnusedFunction]
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Make every client that would start biffd on demand only reach a running one.

    The hooks and the CLI go through biffd, and ``HostConnector.connect`` starts
    it when it is down.  In the default suite that would launch a real daemon (or
    ask the developer's service manager to), so a test that wants a daemon runs
    its own and points the run directory at it; with none running the client sees
    biffd unreachable, as a host without biffd does.  Tests marked
    ``host_connector`` test the connector itself and keep the real one.
    """
    node = request.node  # pyright: ignore[reportUnknownMemberType,reportUnknownVariableType]
    if node.get_closest_marker("host_connector"):  # pyright: ignore[reportUnknownMemberType]
        return
    monkeypatch.setattr(HostConnector, "connect", HostConnector.connect_running)


_SESSION_TOKEN_VARIABLE = "BIFF_TEST_SESSION_TOKEN"
"""Names this pytest run in the environment of every process it starts."""


def biffd_children() -> list[psutil.Process]:
    """Return the ``biffd`` processes this pytest run started and still has.

    A daemon an MCP child started outlives that child and leaves the process
    tree, so the tree alone would miss it: every process of the run carries the
    run's token in its environment, and that finds the orphans too.
    """
    token = os.environ.get(_SESSION_TOKEN_VARIABLE, "")
    mine = {child.pid for child in psutil.Process().children(recursive=True)}
    return [
        process
        for process in psutil.process_iter()
        if _is_biffd(_cmdline(process))
        and (process.pid in mine or (token and _token_of(process) == token))
    ]


def _token_of(process: psutil.Process) -> str:
    try:
        return process.environ().get(_SESSION_TOKEN_VARIABLE, "")
    except psutil.Error:  # another user's, or exited
        return ""


def _is_biffd(cmdline: list[str]) -> bool:
    """Whether *cmdline* is ``biffd`` or its ``biff daemon serve`` spelling."""
    return any(Path(arg).name == "biffd" for arg in cmdline[:3]) or any(
        pair == ("daemon", "serve") for pair in itertools.pairwise(cmdline)
    )


def _cmdline(process: psutil.Process) -> list[str]:
    try:
        return process.cmdline()
    except psutil.Error:  # it exited between listing and reading
        return []


@pytest.fixture(scope="session", autouse=True)
def _no_biffd_children_at_exit() -> Iterator[None]:  # pyright: ignore[reportUnusedFunction]
    """Fail the run when a test left a ``biffd`` of its own running.

    The default suite never needs a real daemon, so any child named ``biffd`` when
    the session ends was started by something that should have been faked.
    """
    os.environ[_SESSION_TOKEN_VARIABLE] = uuid.uuid4().hex
    yield
    leftovers = biffd_children()
    os.environ.pop(_SESSION_TOKEN_VARIABLE, None)
    assert leftovers == []


@pytest.fixture(autouse=True)
def _not_in_github_actions(  # pyright: ignore[reportUnusedFunction]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Strip ``GITHUB_ACTIONS`` so the suite behaves the same on a CI runner.

    ``biff wall`` refuses to post from CI on the local relay; the tests that
    exercise that refusal set the variable themselves.
    """
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)


@pytest.fixture(autouse=True)
def _reset_description_globals() -> Iterator[None]:  # pyright: ignore[reportUnusedFunction]
    """Clear the process-wide session state around every test.

    ``SessionCaptureMiddleware`` stores the MCP session in ``PROCESS_SESSION``
    on every client ``initialize``, the ``tty`` tool sets its tty name there,
    and the in-process poller keeps the biff-enabled and last-spoken-wall
    globals in ``_descriptions``.  Nothing clears them when a test ends, so a
    stale (closed, wrong-event-loop) session leaks into the
    next test's background poller and NATS callbacks — a later test then
    fails only under certain orderings.  Resetting before and after each
    test makes ordering irrelevant.
    """
    reset_session()
    yield
    reset_session()


@pytest.fixture(autouse=True)
def _silence_vox(request: pytest.FixtureRequest) -> Iterator[None]:  # pyright: ignore[reportUnusedFunction]
    """Prevent vox from speaking during tests.

    Patches ``vox_binary`` to return ``None`` so
    ``speak_fire_and_forget`` is a no-op — no audio output,
    no subprocess spawned, no system state changed.

    Tests marked ``@pytest.mark.vox`` opt out and manage
    vox mocking themselves.
    """
    node = request.node  # pyright: ignore[reportUnknownMemberType,reportUnknownVariableType]
    if node.get_closest_marker("vox"):  # pyright: ignore[reportUnknownMemberType]
        yield
        return
    with patch("biff.integration.vox.vox_binary", return_value=None):
        yield


def _find_free_port() -> int:
    """Find an available TCP port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


@pytest.fixture(scope="session")
def nats_server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """Start a nats-server with JetStream for the test session.

    Returns the server URL (e.g. ``nats://127.0.0.1:14222``).
    Shared across all test directories that need a NATS server.

    The JetStream store lives in a per-session temp directory so every
    run starts with an empty KV.  Without an explicit ``--store_dir`` the
    server defaults to ``$TMPDIR/nats/jetstream`` — a fixed path that
    survives across sessions.  There, ``biff-names`` reservations pile up
    forever (``ttyN`` climbs into the thousands, breaking presence tests)
    and the file store eventually corrupts, wedging connections with
    ``Disconnected after 0s connected``.
    """
    exe = shutil.which("nats-server")
    if exe is None:
        pytest.skip("nats-server not found on PATH")

    port = _find_free_port()
    url = f"nats://127.0.0.1:{port}"
    store_dir = tmp_path_factory.mktemp("nats-jetstream")

    proc = subprocess.Popen(  # noqa: S603
        [exe, "-js", "-sd", str(store_dir), "-p", str(port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    # Wait for server to be ready
    for _ in range(50):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                break
        except OSError:
            time.sleep(0.1)
    else:
        proc.kill()
        pytest.fail("nats-server did not start within 5 seconds")

    yield url

    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
