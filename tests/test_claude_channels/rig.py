"""A real interactive Claude Code in tmux, and a second biff user to write to it."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import nats

from biff.wire.session_routing import SessionRouting

REPO_ROOT = Path(__file__).resolve().parents[2]
PLUGIN_DIR = Path(os.environ.get("BIFF_CHANNEL_PLUGIN", REPO_ROOT / "plugin")).resolve()
SENDER = "bob"

_PANE_COLUMNS = 220
_PANE_ROWS = 60
_POLL_SECONDS = 0.5
_STARTUP_SECONDS = 60.0
_DELIVERY_SECONDS = 45.0

_SPACES = re.compile(r"\s+")
_ISOLATION = ("--setting-sources", "project,local")


def find_strays(biff_home: Path, since: float, markers: tuple[str, ...]) -> list[Path]:
    """Return files under *biff_home* written since *since* that name a marker.

    A marker is something only the rig knows (its temp root or receiver's name).
    """
    if not biff_home.is_dir():
        return []
    strays: list[Path] = []
    for path in biff_home.rglob("*"):
        try:
            if not path.is_file() or path.stat().st_mtime < since:
                continue
            text = path.read_text(errors="replace")
        except OSError:
            continue
        if any(marker in text or marker in path.name for marker in markers):
            strays.append(path)
    return strays


@contextmanager
def channel_rig(launch: Launch, nats_url: str) -> Generator[ChannelRig]:
    """Yield a rig under one private temp root that is removed however it ends.

    The root is under ``/tmp``, outside the checkout: Claude Code imports every
    ``CLAUDE.md`` above its working directory, and the repo's own ``.tmp`` sits
    under this repository.  The root is made first, so a rig that fails part way
    through construction still has its directories removed.
    """
    root = Path(tempfile.mkdtemp(prefix="biff-channels-", dir="/tmp"))
    rig: ChannelRig | None = None
    try:
        rig = ChannelRig(root, launch, nats_url)
        yield rig
    finally:
        if rig is not None:
            rig.close()
        strays = rig.strays() if rig is not None else []
        shutil.rmtree(root, ignore_errors=True)
        if strays:
            note = f"the rig wrote outside the private biff home: {strays}"
            failure = sys.exc_info()[1]
            if failure is None:
                raise AssertionError(note)
            # The scan runs however setup ended; the original failure stays the
            # error and carries the strays as a note.
            failure.add_note(note)


@dataclass(frozen=True, slots=True)
class Launch:
    """One way of starting the receiving Claude Code, as its argument list."""

    name: str
    channel_flag: str
    uses_plugin_dir: bool
    extra: tuple[str, ...] = ()
    is_isolated: bool = True

    def argv(self, plugin_dir: Path) -> list[str]:
        """Return the ``claude`` argument list that loads the plugin at *plugin_dir*.

        Project and local settings only: the operator's own installed plugins would
        otherwise start a second biff server in the same session.
        """
        argv = ["claude", *(_ISOLATION if self.is_isolated else ()), *self.extra]
        if self.uses_plugin_dir:
            argv += ["--plugin-dir", str(plugin_dir)]
        argv += ["--dangerously-load-development-channels", self.channel_flag]
        return argv


class PaneTimeoutError(AssertionError):
    """A needle never appeared in the pane; the message carries the pane."""


class ChannelRig:
    """A throwaway biff repo with a receiving Claude Code and a sending CLI.

    Claude, its hooks and the proxy share the daemon's private HOME. Only the
    temporary repository is trusted. No account or model endpoint is required.
    """

    def __init__(self, root: Path, launch: Launch, nats_url: str) -> None:
        """Lay out the repo and the private home under *root*.

        Both users reach each other through the NATS server at *nats_url*; talk
        has no local relay, so the invite can only arrive over NATS.
        """
        if not re.fullmatch(r"nats://127\.0\.0\.1:\d+", nats_url):
            raise ValueError("expected a private loopback NATS server")
        self._nats_url = nats_url
        self._root = root
        self._daemon: subprocess.Popen[bytes] | None = None
        self._sessions: dict[str, str] = {}
        self._started = time.time()
        # One name per rig: a name shared through the NATS server would carry the
        # last rig's unread mail into this one.
        self.receiver = f"alice{uuid.uuid4().hex[:6]}"
        self._launch = launch
        self._home = root / "home"
        self._repo = root / "repo"
        self._bin = root / "bin"
        self._plugin = root / "plugin"
        self._socket = str(root / "tmux.sock")
        self._session = "recv"
        for path in (self._home, self._repo, self._bin):
            path.mkdir(parents=True)
        # The daemon discards BIFF_USER and resolves a GitHub identity itself.
        gh = self._bin / "gh"
        gh.write_text(f"#!/bin/sh\nprintf '{self.receiver}\\tAlice\\n'\n")
        gh.chmod(0o700)
        # Claude may use its usual login, but its proxy, hook and CLI children
        # must always use this test's private daemon and checkout.
        for name in ("mcp-proxy", "biff"):
            target = (
                shutil.which(name)
                if name == "mcp-proxy"
                else str(Path(sys.executable).with_name(name))
            )
            if target is None:
                continue
            wrapper = self._bin / name
            wrapper.write_text(
                f"#!/bin/sh\nexport HOME={shlex.quote(str(self._home))}\n"
                f'exec {shlex.quote(target)} "$@"\n'
            )
            wrapper.chmod(0o700)
        settings = {
            "hasCompletedOnboarding": True,
            "theme": "dark",
            "projects": {str(self._repo): {"hasTrustDialogAccepted": True}},
        }
        (self._home / ".claude.json").write_text(json.dumps(settings))
        self._init_repo()

    @property
    def log(self) -> Path:
        """The ``biff.log`` the receiving session's server writes."""
        return self._home / ".punt-labs" / "biff" / "logs" / "biff.log"

    @property
    def command(self) -> str:
        """The ``claude`` command line the receiver was started with."""
        return " ".join(self._launch.argv(self._plugin))

    def strays(self) -> list[Path]:
        """Check for Biff state under the temporary root outside HOME."""
        return find_strays(
            self._root / ".punt-labs/biff",
            self._started,
            (str(self._root), self.receiver),
        )

    def start_receiver(self, name: str = "recv", *, declare_pid: bool = False) -> None:
        """Start Claude Code in a detached tmux session and wait for the handshake."""
        if self._daemon is None:
            self._copy_plugin()
            self._start_daemon()
        self._session = name
        self._sessions[name] = str(uuid.uuid4())
        # exec preserves the PID that tmux reports for this pane. Some versions
        # of Claude expose only the session UUID to their MCP subprocesses.
        prefix = ["/bin/sh", "-c", 'exec env CLAUDE_PID=$$ "$@"', "rig"]
        auth_home = os.environ.get("BIFF_CHANNEL_AUTH_HOME")
        login = ["env", f"HOME={auth_home}"] if auth_home else []
        self._tmux(
            "new-session",
            "-d",
            "-s",
            self._session,
            "-x",
            str(_PANE_COLUMNS),
            "-y",
            str(_PANE_ROWS),
            "-c",
            str(self._repo),
            *login,
            *(prefix if declare_pid else []),
            *self._launch.argv(self._plugin),
            "--session-id",
            self._sessions[name],
        )
        self._tmux("set-option", "-t", self._session, "remain-on-exit", "on")
        self._answer_prompts_until(self._handshake_logged, _STARTUP_SECONDS)

    def send_mail(self, text: str) -> None:
        """Send *text* from the second user to the receiver."""
        self._biff("write", self.receiver, text)

    def post_wall(self, text: str) -> None:
        """Post a wall from the second user."""
        self._biff("wall", text)

    def invite_to_talk(self, text: str) -> None:
        """Publish a talk invite from the second user to the receiver's session.

        No CLI verb sends an invite (``biff talk`` carries lines over the inbox),
        so this publishes the frame the REPL and the MCP ``talk`` tool publish.
        """
        asyncio.run(self._publish_invite(text))

    async def _publish_invite(self, text: str) -> None:
        key = self._receiver_key()
        frame = {
            "type": "invite",
            "from": SENDER,
            "from_tty": "tty1",
            "body": text,
            "from_key": f"{SENDER}:{uuid.uuid4().hex[:16]}",
            "to_key": key,
        }
        nc = await nats.connect(self._nats_url)  # pyright: ignore[reportUnknownMemberType]
        try:
            await nc.publish(f"biff.talk.notify.{key}", json.dumps(frame).encode())
            await nc.flush()
        finally:
            await nc.close()

    def wait_for_pane(self, pattern: str) -> str:
        """Return the pane once *pattern* matches it; raise with the pane on timeout."""
        wanted = re.compile(pattern)
        deadline = time.monotonic() + _DELIVERY_SECONDS
        while time.monotonic() < deadline:
            pane = self.pane()
            if wanted.search(_SPACES.sub(" ", pane)):
                return pane
            self._answer_prompts()
            time.sleep(_POLL_SECONDS)
        msg = (
            f"{pattern!r} never appeared in the pane of {self._launch.name} "
            f"({self.command}) within {_DELIVERY_SECONDS:.0f}s\n"
            f"--- pane ---\n{self.pane()}\n--- end pane ---\n"
            f"--- biff.log tail ---\n{self.log_text()[-2000:]}\n--- end log ---"
        )
        raise PaneTimeoutError(msg)

    def _receiver_key(self) -> str:
        """Return the receiver's session key, ``alice:<session id>``."""
        return SessionRouting(self._sessions[self._session]).session_key(self.receiver)

    def pane(self) -> str:
        """Return the receiver's pane with its scrollback, wrapped lines joined."""
        return self._tmux(
            "capture-pane", "-p", "-J", "-S", "-300", "-t", f"{self._session}:"
        ).stdout

    def log_text(self) -> str:
        """Return ``biff.log``, or an empty string before the server wrote it."""
        return self.log.read_text() if self.log.exists() else ""

    def close(self) -> None:
        """Kill the tmux server this rig started."""
        subprocess.run(  # noqa: S603
            ["tmux", "-S", self._socket, "kill-server"],  # noqa: S607
            env=self._env(self.receiver),
            check=False,
            capture_output=True,
        )

        if self._daemon is not None:
            self._daemon.terminate()
            try:
                self._daemon.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self._daemon.kill()
                self._daemon.wait(timeout=10)

    def _start_daemon(self) -> None:
        port = self._home / ".punt-labs/biff/run/serve.port"
        with (self._root / "daemon.log").open("w") as log:
            self._daemon = subprocess.Popen(  # noqa: S603
                [
                    sys.executable,
                    Path(__file__).with_name("observe.py"),
                    Path(sys.executable).with_name("biffd"),
                    "--port",
                    "0",
                ],
                env=self._env(self.receiver),
                cwd=self._repo,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        deadline = time.monotonic() + 15
        while not port.exists():
            if self._daemon.poll() is not None or time.monotonic() >= deadline:
                raise RuntimeError((self._root / "daemon.log").read_text())
            time.sleep(0.05)

    def _copy_plugin(self) -> None:
        """Use the shipped proxy arguments and a pinned executable."""
        shutil.copytree(PLUGIN_DIR, self._plugin)
        # The nudge hook injects "You have N unread biff messages" and would tell
        # the model about mail even when no channel event arrives; silence it so
        # only the channel can make the mail show.
        nudge = self._plugin / "hooks" / "unread-nudge.sh"
        nudge.write_text("#!/bin/sh\nexit 0\n")
        manifest = self._plugin / ".claude-plugin" / "plugin.json"
        data = json.loads(manifest.read_text())
        server = data["mcpServers"]["tty"]
        assert server["command"] == "mcp-proxy" and server["args"] == [
            "--config",
            "${BIFF_PROXY_PROFILE:-biff}",
            "--profile-version",
            "1",
        ]
        server["command"] = str(self._bin / "mcp-proxy")
        manifest.write_text(json.dumps(data, indent=2) + "\n")

    def _init_repo(self) -> None:
        env = self._env(SENDER)
        hooks = self._repo / ".git" / "hooks"
        steps = (
            [str(self._bin / "biff"), "proxy-profile", "install"],
            ["git", "init", "-q", "-b", "main"],
            # A local hooks path, so project enable never reads or writes a global one.
            ["git", "config", "--local", "core.hooksPath", str(hooks)],
            ["git", "commit", "-q", "--allow-empty", "-m", "init"],
        )
        for argv in steps:
            subprocess.run(  # noqa: S603
                argv, cwd=self._repo, env=env, check=True, capture_output=True
            )
        config = self._repo / ".punt-labs" / "biff" / "config.local.yaml"
        config.parent.mkdir(parents=True)
        config.with_name("enabled").touch()
        config.write_text(f"relay:\n  url: {self._nats_url}\n")

    def _env(self, user: str) -> dict[str, str]:
        """Build the environment for *user* from nothing the operator's shell steers.

        Ambient ``BIFF_*`` (a relay URL would override the rig's), Claude Code's own
        markers and ``GIT_*`` are dropped, and git reads no global or system config.
        """
        env = {
            "PATH": os.pathsep.join(
                (str(self._bin), str(Path(sys.executable).parent), os.environ["PATH"])
            ),
            "USER": user,
            "LOGNAME": user,
            "HOME": str(self._home),
            "TMPDIR": str(self._root),
            "LANG": "C.UTF-8",
            "SHELL": "/bin/sh",
            "PYTHONDONTWRITEBYTECODE": "1",
            "BIFF_RELAY_URL": self._nats_url,
            "ANTHROPIC_BASE_URL": "http://127.0.0.1:1",
            "ANTHROPIC_AUTH_TOKEN": "test-only",
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "DISABLE_AUTOUPDATER": "1",
        }
        env["BIFF_USER"] = user
        # Channel delivery uses the operator's normal Claude login only on
        # explicit request. Biff always keeps a private home and local relay.
        if os.environ.get("BIFF_CHANNEL_AUTH_HOME"):
            for key in (
                "ANTHROPIC_BASE_URL",
                "ANTHROPIC_AUTH_TOKEN",
                "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC",
            ):
                env.pop(key)
        env["PUNT_TELEMETRY"] = "off"
        env["GIT_CONFIG_GLOBAL"] = os.devnull
        env["GIT_CONFIG_NOSYSTEM"] = "1"
        env["GIT_AUTHOR_NAME"] = env["GIT_COMMITTER_NAME"] = "rig"
        env["GIT_AUTHOR_EMAIL"] = env["GIT_COMMITTER_EMAIL"] = "rig@example.invalid"
        return env

    def _biff(self, *args: str) -> None:
        subprocess.run(  # noqa: S603
            [Path(sys.executable).with_name("biff"), "--user", SENDER, *args],
            cwd=self._repo,
            env=self._env(SENDER),
            check=True,
            capture_output=True,
            timeout=60,
        )

    def _tmux(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603
            ["tmux", "-f", os.devnull, "-S", self._socket, *args],  # noqa: S607
            # The first call starts the tmux server, whose environment every pane
            # inherits, so it gets the cleaned one, not the operator's shell's.
            env=self._env(self.receiver),
            check=True,
            capture_output=True,
            text=True,
        )

    def pane_pid(self) -> str:
        """Return the process ID of the current Claude Code pane."""
        return self._tmux(
            "display-message", "-p", "-t", f"{self._session}:", "#{pane_pid}"
        ).stdout.strip()

    def connections(self) -> dict[str, str | None]:
        """Map initialized proxy sessions to their optional X-Biff-Run values."""
        path = self._repo / "connections.jsonl"
        active: dict[str, str | None] = {}
        if path.exists():
            for line in path.read_text().splitlines():
                event, session, run, cwd = json.loads(line)
                if event == "tools/list":
                    assert cwd == str(self._repo)
                    active[session] = run
                elif event == "websocket.disconnect":
                    active.pop(session, None)
        return active

    def _handshake_logged(self) -> bool:
        return self._sessions[self._session] in self.connections()

    def _answer_prompts_until(self, done: Callable[[], bool], seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if done():
                return
            self._answer_prompts()
            time.sleep(_POLL_SECONDS)
        msg = (
            f"{self._launch.name}: no MCP handshake in {seconds:.0f}s\n"
            f"--- pane ---\n{self.pane()}\n--- end pane ---\n"
            f"{self.connections()} {(self._root / 'daemon.log').read_text()[-1500:]}"
        )
        raise PaneTimeoutError(msg)

    def _answer_prompts(self) -> None:
        target = f"{self._session}:"
        pane = self._tmux("capture-pane", "-p", "-J", "-t", target).stdout
        if "Yes, I trust this folder" in pane and str(self._repo) in pane:
            self._tmux("send-keys", "-t", target, "Down", "Enter")
            time.sleep(1)
            return
        if "I am using this for local development" in pane:
            self._tmux("send-keys", "-t", target, "Enter")
            time.sleep(1)
