"""A user's machine in a temp dir: biffd under its service file, Claude Code's hooks."""

from __future__ import annotations

import asyncio
import contextlib
import http.client
import json
import os
import re
import shutil
import signal
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import TextContent

from tests._stdio import STDIO_SCRIPT
from tests.test_plugins.hook_proxy import proxy_path

if TYPE_CHECKING:
    from tests.test_upgrade_e2e.service import ServiceLaunch

__all__ = ["HookRun", "ToolAnswer", "UpgradeRig"]

REPO_ROOT = Path(__file__).resolve().parents[2]
PLUGIN_DIR = REPO_ROOT / "plugin"
TOOL_PREFIX = "mcp__plugin_biff_tty__"
_VENV_BIN = Path(sys.executable).parent
_START_SECONDS = 30.0
_SH = "/bin/sh"


@dataclass(frozen=True, slots=True)
class HookRun:
    """One hook command Claude Code ran, and what it answered."""

    command: str
    returncode: int
    stdout: str
    stderr: str


@dataclass(frozen=True, slots=True)
class ToolAnswer:
    """What a tool call returned to the model."""

    tool: str
    is_error: bool
    text: str


class UpgradeRig:
    """Everything a user's machine holds, under one temp root and its own ``HOME``.

    The daemon runs with exactly the environment of its service file.  The hooks
    and stdio host run with the environment Claude Code gives them: a ``PATH``
    that also holds *gh_dir*, standing in for ``/opt/homebrew/bin``, where a stub
    ``gh`` answers with a GitHub login.
    """

    GH_LOGIN = "stub-gh-login"
    OBSERVER = "observer"

    def __init__(self, root: Path, launch: ServiceLaunch, gh_dir: Path) -> None:
        """Lay out the home, the repository and the stub ``gh`` under *root*."""
        self._root = root
        self._launch = launch
        self._gh_dir = gh_dir
        self.home = root / "home"
        self.repo = root / "repo"
        self._daemon: asyncio.subprocess.Process | None = None
        for path in (self.home, self.repo):
            path.mkdir(parents=True, exist_ok=True)
        # Keep only the test proxy directory, never the operator's PATH.
        self._proxy_dir = proxy_path(self.home).partition(os.pathsep)[0]

    @property
    def login(self) -> str:
        """The OS login name biffd falls back to when no ``gh`` answers."""
        return self._launch.login

    @property
    def biff_log(self) -> Path:
        """The ``biff.log`` every biff process of this home writes."""
        return self.home / ".punt-labs" / "biff" / "logs" / "biff.log"

    @property
    def daemon_output(self) -> Path:
        """What the daemon printed, as launchd's ``StandardOutPath`` would hold it."""
        return self._root / "biffd.out"

    def logs(self) -> str:
        """Return the daemon's output and ``biff.log``, for a failure message."""
        parts = [self.daemon_output, self.biff_log]
        return "\n".join(
            f"--- {p.name} ---\n{p.read_text(errors='replace')}"
            for p in parts
            if p.exists()
        )

    def client_env(self) -> dict[str, str]:
        """Return the environment Claude Code gives a hook or MCP server."""
        return {
            "PATH": os.pathsep.join(
                (str(self._gh_dir), self._proxy_dir, str(_VENV_BIN), "/usr/bin", "/bin")
            ),
            "HOME": str(self.home),
            "USER": self._launch.env["USER"],
            "LOGNAME": self._launch.env["LOGNAME"],
            "PUNT_TELEMETRY": "off",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "CLAUDE_PLUGIN_ROOT": str(PLUGIN_DIR),
            # The hook accepts CLAUDE_PID only when it is a live ancestor.
            "CLAUDE_PID": str(os.getpid()),
        }

    async def init_repo(self) -> None:
        """Make the repository a git checkout with biff enabled, as ``biff enable``."""
        git = shutil.which("git", path=self.client_env()["PATH"])
        assert git is not None, "git is not on the clients' PATH"
        git_env = {
            **self.client_env(),
            "GIT_AUTHOR_NAME": "rig",
            "GIT_COMMITTER_NAME": "rig",
            "GIT_AUTHOR_EMAIL": "rig@example.invalid",
            "GIT_COMMITTER_EMAIL": "rig@example.invalid",
        }
        hooks = self.repo / ".git" / "hooks"
        for argv in (
            [git, "init", "-q", "-b", "main"],
            [git, "config", "--local", "core.hooksPath", str(hooks)],
            [git, "commit", "-q", "--allow-empty", "-m", "init"],
            [str(_VENV_BIN / "biff"), "enable", "--scope", "project"],
        ):
            done = await self._run(argv, cwd=self.repo, env=git_env)
            assert done.returncode == 0, f"{argv}: {done.stderr}"

    async def start_daemon(self) -> None:
        """Run the service file's command, in its environment, until it is healthy."""
        with self.daemon_output.open("wb") as out:
            self._daemon = await asyncio.create_subprocess_exec(
                *self._launch.argv,
                env=self._launch.env,
                cwd="/",  # launchd starts an agent in /
                stdout=out,
                stderr=asyncio.subprocess.STDOUT,
            )
        deadline = time.monotonic() + _START_SECONDS
        while time.monotonic() < deadline and self._daemon.returncode is None:
            if await asyncio.to_thread(self._is_healthy):
                return
            await asyncio.sleep(0.1)
        msg = f"biffd did not answer /health\n{self.logs()}"
        raise AssertionError(msg)

    @property
    def _port_file(self) -> Path:
        """Where biffd, started with ``--port 0``, writes the port it bound."""
        return (
            Path(self._launch.env["HOME"])
            / ".punt-labs"
            / "biff"
            / "run"
            / "serve.port"
        )

    def _is_healthy(self) -> bool:
        """Return whether ``/health`` answers 200 with biffd's JSON."""
        try:
            port = int(self._port_file.read_text().strip())
        except (FileNotFoundError, ValueError):
            return False  # not bound yet, or the file is half written
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
        try:
            conn.request("GET", "/health")
            reply = conn.getresponse()
            body = reply.read()
        except OSError:
            return False
        finally:
            conn.close()
        return reply.status == http.client.OK and "version" in json.loads(body)

    async def stop_daemon(self) -> None:
        """Stop the daemon and wait for it, so its home is not removed under it."""
        if self._daemon is None or self._daemon.returncode is not None:
            return
        self._daemon.terminate()
        try:
            await asyncio.wait_for(self._daemon.wait(), timeout=45)
        except TimeoutError:
            self._daemon.kill()
            await self._daemon.wait()

    async def run_hooks(
        self, event: str, value: str, payload: dict[str, object]
    ) -> list[HookRun]:
        """Run the plugin's hook commands for *event* as Claude Code does.

        *value* is what a matcher is tried against: the source of a session start,
        the name of a tool.  The hook gets *payload* on stdin and runs in the
        payload's ``cwd``.
        """
        hooks = json.loads((PLUGIN_DIR / "hooks" / "hooks.json").read_text())["hooks"]
        runs: list[HookRun] = []
        for entry in hooks[event]:
            if not re.fullmatch(entry.get("matcher", ".*"), value):
                continue
            for hook in entry["hooks"]:
                command = hook["command"].replace(
                    "${CLAUDE_PLUGIN_ROOT}", str(PLUGIN_DIR)
                )
                runs.append(
                    await self._run(
                        [_SH, "-c", command],
                        cwd=Path(str(payload["cwd"])),
                        env=self.client_env(),
                        stdin=json.dumps(payload),
                    )
                )
        return runs

    async def start_session(self, session_id: str, cwd: Path) -> list[HookRun]:
        """Run the SessionStart hooks of a new ``startup`` session."""
        return await self.run_hooks(
            "SessionStart", "startup", self._start_payload(session_id, cwd)
        )

    async def start_session_directly(self, session_id: str, cwd: Path) -> HookRun:
        """Run the session-start proxy directly, without the script around it.

        The plugin's script ends in ``|| true``, so a hook that fails there is
        invisible; this shows its exit status and what it said.
        """
        return await self._run(
            [
                str(Path(self._proxy_dir) / "mcp-proxy"),
                "--config",
                "biff",
                "--profile-version",
                "1",
                "--hook",
                "session-start",
            ],
            cwd=cwd,
            env=self.client_env(),
            stdin=json.dumps(self._start_payload(session_id, cwd)),
        )

    async def who(self) -> str:
        """Return what ``biff who`` prints for an observer, from the repository."""
        done = await self._run(
            [str(_VENV_BIN / "biff"), "--user", self.OBSERVER, "who"],
            cwd=self.repo,
            env=self.client_env(),
        )
        return done.stdout + done.stderr

    @classmethod
    def users_in(cls, who: str) -> set[str]:
        """Return the users the rows of a ``who`` listing name, bar the observer."""
        names = {
            line.split()[0].partition(":")[0]
            for line in who.splitlines()[1:]
            if line.strip()
        }
        return names - {cls.OBSERVER}

    @staticmethod
    async def _run(
        argv: list[str], *, cwd: Path, env: dict[str, str], stdin: str = ""
    ) -> HookRun:
        """Run *argv* (an absolute executable) and return how it ended."""
        # Its own process group, so a timeout kills the command and what it started.
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=cwd,
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        try:
            out, err = await asyncio.wait_for(
                proc.communicate(stdin.encode()), timeout=60
            )
        except TimeoutError:
            UpgradeRig._kill_group(proc)
            out, err = await proc.communicate()
            msg = (
                f"{' '.join(argv)} did not finish within 60s\n"
                f"stdout: {out.decode()}\nstderr: {err.decode()}"
            )
            raise AssertionError(msg) from None
        except asyncio.CancelledError:
            UpgradeRig._kill_group(proc)
            await proc.wait()
            raise
        assert proc.returncode is not None
        return HookRun(" ".join(argv), proc.returncode, out.decode(), err.decode())

    @staticmethod
    def _kill_group(proc: asyncio.subprocess.Process) -> None:
        """Kill *proc* and everything it started; one already gone is fine."""
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)

    @staticmethod
    def _start_payload(session_id: str, cwd: Path) -> dict[str, object]:
        return {
            "session_id": session_id,
            "cwd": str(cwd),
            "hook_event_name": "SessionStart",
            "source": "startup",
        }

    async def stamped(
        self, session_id: str, cwd: Path, tool: str, args: dict[str, object]
    ) -> dict[str, object]:
        """Return *args* as the PreToolUse hook rewrites them, with ``_caller``."""
        payload: dict[str, object] = {
            "session_id": session_id,
            "cwd": str(cwd),
            "hook_event_name": "PreToolUse",
            "tool_name": TOOL_PREFIX + tool,
            "tool_input": args,
        }
        (run,) = await self.run_hooks("PreToolUse", TOOL_PREFIX + tool, payload)
        updated: dict[str, object] = json.loads(run.stdout)["hookSpecificOutput"][
            "updatedInput"
        ]
        return updated

    async def call_tools(
        self, session_id: str, cwd: Path, calls: list[tuple[str, dict[str, object]]]
    ) -> list[ToolAnswer]:
        """Start the stdio host in the repository root and make *calls* through it."""
        server = StdioServerParameters(
            command=sys.executable,
            args=[STDIO_SCRIPT],
            env=self.client_env(),
            cwd=self.repo,
        )
        answers: list[ToolAnswer] = []
        async with (
            stdio_client(server) as (read, write),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            for tool, args in calls:
                stamped = await self.stamped(session_id, cwd, tool, args)
                result = await session.call_tool(tool, stamped)
                text = "".join(
                    part.text
                    for part in result.content
                    if isinstance(part, TextContent)
                )
                answers.append(ToolAnswer(tool, result.is_error, text))
        return answers

    @classmethod
    def write_gh(cls, gh_dir: Path) -> None:
        """Write a ``gh`` into *gh_dir* that answers ``gh api user`` with a login."""
        gh_dir.mkdir(parents=True, exist_ok=True)
        gh = gh_dir / "gh"
        gh.write_text(f"#!{sys.executable}\nprint('{cls.GH_LOGIN}\\tStub')\n")
        gh.chmod(0o755)
