"""Validate the actual published profile and record concurrent hook deliveries."""

from __future__ import annotations

import json
import os
import signal
import stat
import sys
import time
import tomllib
from pathlib import Path

PROFILE = ".punt-labs/mcp-proxy/biff.toml"
type Delivery = tuple[int, int, str, str, str, str]


def overlap(rows: list[Delivery]) -> bool:
    if len(rows) < 2 or len(rows) % 2:
        return False
    ordered = sorted(rows)
    for first, second in zip(ordered[::2], ordered[1::2], strict=True):
        if first[1] <= second[0] or first[2] == second[2] or first[3] == second[3]:
            return False
    return True


def attributed(rows: list[Delivery]) -> bool:
    return overlap(rows) and all(
        s == actual and pid == agent and s and pid
        for _, _, s, pid, actual, agent in rows
    )


def validate(profile: Path) -> None:
    doc = tomllib.loads(profile.read_text())
    required = {
        "auth": "challenge-response",
        "transport": "websocket",
        "hooks": "http",
        "proof_namespace": "biffd",
        "harness": "claude",
        "version": 1,
        "run_directory": ".punt-labs/biff/run",
        "discovery": "run-directory",
        "port_file": "serve.port",
        "token_file": "serve.token",
        "url": "/mcp",
        "challenge_path": "/auth/challenge",
        "bind_path": "/auth/bind",
        "hook_path": "/hooks/{event}",
        "session_header": "X-Biff-Session",
        "run_header": "X-Biff-Run",
        "cwd_header": "X-Biff-Cwd",
        "plugin_root_header": "X-Biff-Plugin-Root",
        "channel_flags_header": "X-Biff-Channel-Flags",
        "health_path": "/health",
        "hook_mode": "wait",
    }
    if (
        doc != {profile.stem: required}
        or type(doc[profile.stem]["version"]) is not int
        or profile.is_symlink()
        or profile.stat().st_mode & 0o077
    ):
        raise ValueError("invalid profile")


def interrupt(root: Path) -> None:
    pid = os.getppid()
    parent = Path(f"/proc/{pid}")
    args = (parent / "cmdline").read_bytes().split(b"\0")
    if args[1:3] != [
        os.fsencode(root / "bin/biff"),
        b"install",
    ] or f"HOME={root}/home".encode() not in (parent / "environ").read_bytes().split(
        b"\0"
    ):
        raise RuntimeError("not the private installing process")
    os.kill(pid, signal.SIGKILL)
    (root / "killed").write_text(str(pid))


def hook(root: Path, host: str, *, misroute: bool) -> None:
    start = time.monotonic_ns()
    key = "OPENCODE" if host == "opencode" else "CLAUDE_CODE"
    data = json.load(sys.stdin)
    session = data["session_id"]
    if (
        session != os.environ[key + "_SESSION_ID"]
        or data["hook_event_name"] != "PreToolUse"
        or data["tool_name"] != "mcp__tty__who"
        or data["tool_input"] != {}
    ):
        raise ValueError("invalid caller probe")
    agent = os.environ["OPENCODE_PID" if host == "opencode" else "CLAUDE_PID"]
    pending = root / "pending"
    pending.mkdir(exist_ok=True)
    ticket = pending / f"{start}-{os.getpid()}"
    staged = root / ticket.name
    staged.write_text(json.dumps([session, agent]))
    staged.rename(ticket)
    # Hosts are verified sequentially, with two simultaneous calls per host.
    # An earlier pair must never satisfy the barrier for the next host.
    position = sorted(pending.iterdir()).index(ticket)
    start_of_pair = position - position % 2
    while len(list(pending.iterdir())) < start_of_pair + 2:
        if time.monotonic_ns() - start > 2_000_000_000:
            raise TimeoutError("hook calls did not overlap")
        time.sleep(0.005)
    actual, delivered = session, agent
    peer = sorted(pending.iterdir())[start_of_pair]
    if misroute and peer != ticket:
        actual, delivered = json.loads(peer.read_text())
    caller = {"session_id": actual, "agent_id": delivered}
    result = {"hookSpecificOutput": {"updatedInput": {"_caller": caller}}}
    sys.stdout.write(json.dumps(result) + "\n")
    sys.stdout.flush()
    row = (start, time.monotonic_ns(), session, agent, actual, delivered)
    with (root / "routes").open("a") as routes:
        routes.write(json.dumps([host, session, agent]) + "\n")
    with (root / "deliveries").open("a") as log:
        log.write(json.dumps(row) + "\n")


def proxy(root: Path, args: list[str], version: str) -> str:
    if args == ["--version"]:
        (root / "version").write_text(version)
        return f"mcp-proxy {version}"
    if (
        len(args) < 5
        or args[1] not in {"biff", "devin"}
        or args[:4] != ["--config", args[1], "--profile-version", "1"]
    ):
        raise ValueError("unsupported proxy invocation")
    profile = (Path.home() / PROFILE).with_name(f"{args[1]}.toml")
    validate(profile)
    prior = root / "prior"
    fault = ""
    if (
        profile.parent == (root / "home" / PROFILE).parent
        and prior.exists()
        and (
            prior.read_bytes() != profile.read_bytes()
            if args[1] == "biff"
            else (root / "devin-before").exists()
            and (root / "devin-before").read_text()
            != str(stat.S_IMODE(profile.stat().st_mode))
        )
    ):
        (root / "replaced").touch()
        fault = (root / "fault").read_text()
    if args[4:] == ["--check-config"]:
        (root / f"validated-{profile.stem}").write_bytes(profile.read_bytes())
        if fault == "interrupt-after-profile" and not (root / "killed").exists():
            interrupt(root)
    elif args[4:5] == ["--hook"] and len(args) == 6:
        host = {
            "pre-tool-stamp": "devin" if args[1] == "devin" else "claude",
            "opencode-pre-tool-stamp": "opencode",
        }[args[5]]
        hook(root, host, misroute=fault == "second-session-misattributed")
    else:
        raise ValueError("unknown proxy request")
    return ""
