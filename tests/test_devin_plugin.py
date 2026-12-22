"""Structural and isolated bootstrap checks for the Devin plugin surface."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest
import yaml

if TYPE_CHECKING:
    from collections.abc import Iterator

_SURFACE = Path(__file__).resolve().parent.parent / "devin-plugin"
_CONFIG = ".punt-labs/biff/config.local.yaml"
_IDENTITY = ".punt-labs/ethos/identities/devin.yaml"
_EXPECTED_CONFIG = {
    "team": {"members": ["jmf-pobox", "github-actions"]},
    "peers": {"orgs": ["punt-labs"], "repos": ["local-scripts"]},
}


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(  # noqa: S603
        ["git", "-C", str(repo), *args],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _repo(path: Path) -> Path:
    path.mkdir(parents=True)
    _git(path, "init")
    return path


def _hook() -> str:
    events = json.loads((_SURFACE / "hooks.json").read_text())
    return cast("str", events["SessionStart"][0]["hooks"][0]["command"])


TRACEPARENT = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"

_SEGMENT = "00f067aa0ba902b7"

_OTHER_TRACE = "00-4bf92f3577b34da6a3ce929d0e0e4736-1111111111111111-01"


def _run_hook(
    home: Path,
    project: Path | None = None,
    *,
    traceparent: str = TRACEPARENT,
    session_id: str = "test-session-id",
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", _hook()],
        cwd=home,
        env={
            **os.environ,
            "HOME": str(home),
            "DEVIN_PROJECT_DIR": str(project) if project else "",
            "DEVIN_TRACEPARENT": traceparent,
            "CLAUDE_PLUGIN_ROOT": "",
            "BIFF_RELAY_TOKEN": "test-sensitive-relay-value",
            "MCP_BIFF_DAEMON_TOKEN": "test-sensitive-daemon-value",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
        },
        input=json.dumps(
            {
                "hook_event_name": "SessionStart",
                "source": "startup",
                "session_id": session_id,
            }
        ),
        capture_output=True,
        text=True,
        check=False,
    )


def _server() -> dict[str, object]:
    return cast(
        "dict[str, object]",
        json.loads((_SURFACE / ".mcp.json").read_text())["mcpServers"]["biff"],
    )


def test_manifest_and_server() -> None:
    """The server is a stdio wrapper around mcp-proxy; Devin CLI cannot run
    headerScript, so the authenticated path is the proxy profile."""
    manifest = json.loads((_SURFACE / ".devin-plugin/plugin.json").read_text())
    assert manifest["name"] == "biff"
    assert manifest["author"]["name"] == "Punt Labs"
    server = _server()
    assert "mcpServers" not in manifest
    assert server.keys() == {"command", "args"}
    assert server["command"] == "sh"
    command = cast("list[str]", server["args"])[-1]
    assert "mcp-proxy --config devin" in command
    assert "CLAUDE_CODE_SESSION_ID" in command
    assert "DEVIN_TRACEPARENT" in command
    assert "url" not in server and "headerScript" not in server
    assert "MCP_BIFF_DAEMON_TOKEN" not in json.dumps(server)
    assert "TOKEN" not in json.dumps(manifest).upper()


def test_hook_wiring_and_surface_paths() -> None:
    """Hook commands are self-contained without plugin-root path expansion."""
    events = json.loads((_SURFACE / "hooks.json").read_text())
    hook = events["SessionStart"][0]["hooks"][0]
    assert hook["type"] == "command"
    assert hook["timeout"] == 30
    assert _hook().startswith("#!/bin/sh\n")
    for path in _SURFACE.rglob("*"):
        if not path.is_file():
            continue
        assert "CLAUDE_PLUGIN_ROOT" not in path.read_text()


def test_lifecycle_hook_relay_wiring() -> None:
    """SessionStart, UserPromptSubmit and SessionEnd relay through the script."""
    events = json.loads((_SURFACE / "hooks.json").read_text())
    script = _SURFACE / "scripts" / "biff-hook.sh"
    assert script.is_file() and os.access(script, os.X_OK)
    relays = [
        (name, hook["command"].rsplit(" ", 1)[-1])
        for name, entries in events.items()
        for entry in entries
        for hook in entry["hooks"]
        if "biff-hook.sh" in hook["command"]
    ]
    assert relays == [
        ("SessionStart", "session-start"),
        ("UserPromptSubmit", "unread-nudge"),
        ("SessionEnd", "session-end"),
    ]
    for entry in (
        events["SessionStart"][1],
        events["UserPromptSubmit"][0],
        events["SessionEnd"][0],
    ):
        assert entry["hooks"][0]["command"].startswith(
            '"$DEVIN_PLUGIN_ROOT/scripts/biff-hook.sh" '
        )


def _run_hook_relay(
    cwd: Path, event: str, payload: str
) -> subprocess.CompletedProcess[str]:
    """Run the hook wrapper with a stub mcp-proxy that echoes its stdin."""
    proxy = cwd / "bin" / "mcp-proxy"
    proxy.parent.mkdir(parents=True, exist_ok=True)
    proxy.write_text("#!/bin/sh\ncat\n")
    proxy.chmod(0o755)
    profile = cwd / "home/.punt-labs/mcp-proxy/devin.toml"
    profile.parent.mkdir(parents=True, exist_ok=True)
    profile.touch()
    return subprocess.run(  # noqa: S603
        ["/bin/sh", str(_SURFACE / "scripts" / "biff-hook.sh"), event],
        cwd=cwd,
        env={
            "PATH": f"{proxy.parent}:{os.environ['PATH']}",
            "HOME": str(cwd / "home"),
        },
        input=payload,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )


def test_hook_relay_appends_cwd(tmp_path: Path) -> None:
    """Devin hook payloads omit cwd; the wrapper adds an absolute one."""
    result = _run_hook_relay(
        tmp_path, "unread-nudge", '{"session_id": "s1", "prompt": "hi"}'
    )
    assert result.returncode == 0
    forwarded = json.loads(result.stdout)
    assert forwarded["session_id"] == "s1"
    assert forwarded["cwd"] == str(tmp_path)


def test_hook_relay_appended_cwd_wins(tmp_path: Path) -> None:
    """A duplicated key takes the last value, so the real cwd overrides."""
    result = _run_hook_relay(
        tmp_path, "session-end", '{"session_id": "s1", "cwd": "/bogus"}'
    )
    assert result.returncode == 0
    assert json.loads(result.stdout)["cwd"] == str(tmp_path)


def test_hook_relay_tolerates_non_json(tmp_path: Path) -> None:
    """A malformed payload still reaches the proxy as a bare cwd object."""
    result = _run_hook_relay(tmp_path, "session-end", "not json")
    assert result.returncode == 0
    assert json.loads(result.stdout) == {"cwd": str(tmp_path)}


def _run_tool_output(payload: str) -> subprocess.CompletedProcess[str]:
    """Run the PostToolUse output-carry script against a tool payload."""
    return subprocess.run(  # noqa: S603
        ["/bin/sh", str(_SURFACE / "scripts" / "biff-tool-output.sh")],
        input=payload,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )


def test_tool_output_carry_wiring() -> None:
    """PostToolUse matches every biff tool and runs the carry script."""
    events = json.loads((_SURFACE / "hooks.json").read_text())
    script = _SURFACE / "scripts" / "biff-tool-output.sh"
    assert script.is_file() and os.access(script, os.X_OK)
    entries = events["PostToolUse"]
    assert len(entries) == 1
    assert entries[0]["matcher"] == "mcp__biff__"
    assert entries[0]["hooks"][0]["command"] == (
        '"$DEVIN_PLUGIN_ROOT/scripts/biff-tool-output.sh"'
    )


def test_tool_output_carries_multiline() -> None:
    """Multi-line tool output is re-injected with the verbatim instruction."""
    output = "\\u25b6 NAME K MGR\\n   claude:tty1 jfreeman"
    payload = (
        '{"tool_name":"mcp__biff__who",'
        '"tool_response":{"success":true,"output":"' + output + '"}}'
    )
    result = _run_tool_output(payload)
    assert result.returncode == 0
    context = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
    assert context.startswith("\u25b6 NAME K MGR\n   claude:tty1 jfreeman")
    assert "verbatim" in context


def test_tool_output_skips_single_line() -> None:
    """A one-line result needs no carry: the reply is already the output."""
    payload = (
        '{"tool_name":"mcp__biff__status",'
        '"tool_response":{"success":true,"output":"Biff checkout: enabled"}}'
    )
    result = _run_tool_output(payload)
    assert result.returncode == 0 and result.stdout == ""


def test_tool_output_tolerates_non_json() -> None:
    """A malformed payload produces no carry and no error."""
    result = _run_tool_output("not json")
    assert result.returncode == 0 and result.stdout == ""


def _wake_env(tmp_path: Path, unread: Path, devin: Path) -> dict[str, str]:
    """Env overrides that isolate the watcher inside a tmp tree."""
    return {
        **os.environ,
        "BIFF_WAKE_DATA_DIR": str(tmp_path / "data"),
        "BIFF_WAKE_UNREAD_FILE": str(unread),
        "BIFF_WAKE_DEVIN_BIN": str(devin),
        "BIFF_WAKE_POLL_MS": "50",
        "BIFF_WAKE_LOCKED_MS": "100",
        "BIFF_WAKE_MAX_AGE_MS": "5000",
    }


def _stub_devin(tmp_path: Path, body: str = "exit 0") -> Path:
    """A devin stand-in that records argv then runs *body*."""
    calls = tmp_path / "devin-calls"
    stub = tmp_path / "devin"
    stub.write_text(
        '#!/bin/sh\nprintf \'%s\\n\' "$*" >> "' + str(calls) + '"\n' + body + "\n"
    )
    stub.chmod(0o755)
    return stub


def _watcher(tmp_path: Path, session: str, unread: Path, devin: Path):
    return subprocess.Popen(  # noqa: S603
        [
            shutil.which("node") or "node",
            "--experimental-strip-types",
            str(_SURFACE / "scripts" / "biff-wake.ts"),
            session,
            str(tmp_path),
        ],
        env=_wake_env(tmp_path, unread, devin),
    )


@pytest.mark.skipif(shutil.which("node") is None, reason="node is required")
def test_watcher_injects_once_for_an_unchanged_count(tmp_path: Path) -> None:
    """A nonzero unread count triggers one resume injection, not a loop."""
    unread = tmp_path / "unread.json"
    unread.write_text(json.dumps({"count": 2, "biff_enabled": True}))
    watcher = _watcher(tmp_path, "test-session", unread, _stub_devin(tmp_path))
    calls = tmp_path / "devin-calls"
    try:
        deadline = time.time() + 10
        while time.time() < deadline and not calls.exists():
            time.sleep(0.05)
        assert calls.exists()
        time.sleep(0.3)  # several polls pass; the count never changes
        lines = calls.read_text().strip().splitlines()
        assert len(lines) == 1
        args = lines[0]
        assert "-p" in args and "-r" in args and "test-session" in args
        assert "2 unread messages" in args
    finally:
        watcher.terminate()
        watcher.wait(timeout=10)
    assert watcher.returncode == 0 or watcher.returncode == -15


@pytest.mark.skipif(shutil.which("node") is None, reason="node is required")
def test_watcher_reinjects_after_the_inbox_drains(tmp_path: Path) -> None:
    """A drained-then-refilled inbox earns a second injection."""
    unread = tmp_path / "unread.json"
    unread.write_text(json.dumps({"count": 1}))
    watcher = _watcher(tmp_path, "test-session", unread, _stub_devin(tmp_path))
    calls = tmp_path / "devin-calls"
    try:
        deadline = time.time() + 10
        while time.time() < deadline and not calls.exists():
            time.sleep(0.05)
        assert calls.exists()
        # The watcher treats partial JSON as the end of the session. Publish
        # complete snapshots so a poll can never observe a truncated file.
        staged = unread.with_suffix(".tmp")
        staged.write_text(json.dumps({"count": 0}))
        staged.replace(unread)
        time.sleep(0.3)  # the watcher must observe the drain first
        staged.write_text(json.dumps({"count": 1}))
        staged.replace(unread)
        deadline = time.time() + 10
        while (
            time.time() < deadline and len(calls.read_text().strip().splitlines()) < 2
        ):
            time.sleep(0.05)
        lines = calls.read_text().strip().splitlines()
        assert len(lines) == 2
        assert all("1 unread message" in line for line in lines)
    finally:
        watcher.terminate()
        watcher.wait(timeout=10)


@pytest.mark.skipif(shutil.which("node") is None, reason="node is required")
def test_watcher_uses_cloud_for_devin_ids(tmp_path: Path) -> None:
    """A devin- session id resumes through the cloud flag."""
    unread = tmp_path / "unread.json"
    unread.write_text(json.dumps({"count": 1}))
    watcher = _watcher(tmp_path, "devin-deadbeef", unread, _stub_devin(tmp_path))
    calls = tmp_path / "devin-calls"
    deadline = time.time() + 10
    while time.time() < deadline and not calls.exists():
        time.sleep(0.05)
    assert calls.exists()
    watcher.wait(timeout=10)
    assert "--cloud" in calls.read_text()


@pytest.mark.skipif(shutil.which("node") is None, reason="node is required")
def test_watcher_survives_a_locked_session(tmp_path: Path) -> None:
    """session_locked means live: retry on cooldown instead of exiting."""
    unread = tmp_path / "unread.json"
    unread.write_text(json.dumps({"count": 3}))
    devin = _stub_devin(tmp_path, 'echo "session_locked" >&2; exit 1')
    watcher = _watcher(tmp_path, "live-session", unread, devin)
    try:
        time.sleep(0.5)
        assert watcher.poll() is None
    finally:
        watcher.terminate()
        watcher.wait(timeout=10)


@pytest.mark.skipif(shutil.which("node") is None, reason="node is required")
def test_watcher_exits_without_an_unread_file(tmp_path: Path) -> None:
    """A missing unread file means the session was cleaned up: exit."""
    watcher = _watcher(
        tmp_path, "gone-session", tmp_path / "absent.json", _stub_devin(tmp_path)
    )
    watcher.wait(timeout=10)
    assert watcher.returncode == 0


def _run_hook_relay_env(
    cwd: Path, event: str, payload: str, extra_bin: str = ""
) -> subprocess.CompletedProcess[str]:
    """Run the hook wrapper with stubs for mcp-proxy and any extra tools."""
    proxy = cwd / "bin" / "mcp-proxy"
    proxy.parent.mkdir(parents=True, exist_ok=True)
    proxy.write_text("#!/bin/sh\ncat\n")
    proxy.chmod(0o755)
    if extra_bin:
        stub = cwd / "bin" / "node"
        stub.write_text(extra_bin)
        stub.chmod(0o755)
    profile = cwd / "home/.punt-labs/mcp-proxy/devin.toml"
    profile.parent.mkdir(parents=True, exist_ok=True)
    profile.touch()
    return subprocess.run(  # noqa: S603
        ["/bin/sh", str(_SURFACE / "scripts" / "biff-hook.sh"), event],
        cwd=cwd,
        env={
            "PATH": f"{proxy.parent}:{os.environ['PATH']}",
            "HOME": str(cwd / "home"),
        },
        input=payload,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )


def _node_recorder(tmp_path: Path) -> str:
    return (
        '#!/bin/sh\nprintf \'%s\\n\' "$@" >> "' + str(tmp_path / "node-calls") + '"\n'
    )


def test_wake_watcher_spawns_with_consent(tmp_path: Path) -> None:
    """A wake-opted-in checkout spawns the detached watcher on start."""
    marker = tmp_path / ".punt-labs/biff"
    marker.mkdir(parents=True)
    (marker / "wake").touch()
    result = _run_hook_relay_env(
        tmp_path,
        "session-start",
        '{"session_id": "wake-me"}',
        _node_recorder(tmp_path),
    )
    assert result.returncode == 0
    time.sleep(0.3)
    calls = (tmp_path / "node-calls").read_text()
    assert "biff-wake.ts" in calls and "wake-me" in calls


def test_wake_watcher_stays_off_without_consent(tmp_path: Path) -> None:
    """No .punt-labs/biff/wake marker, no watcher spawn."""
    result = _run_hook_relay_env(
        tmp_path,
        "session-start",
        '{"session_id": "wake-me"}',
        _node_recorder(tmp_path),
    )
    assert result.returncode == 0
    time.sleep(0.3)
    assert not (tmp_path / "node-calls").exists()


@pytest.mark.parametrize(
    "name",
    [
        "who",
        "read",
        "write",
        "wall",
        "finger",
        "last",
        "plan",
        "tty",
        "mesg",
        "status",
        "talk",
    ],
)
def test_skills(name: str) -> None:
    """Each skill declares its name and the shared MCP invocation interface."""
    text = (_SURFACE / "skills" / name / "SKILL.md").read_text()
    metadata = yaml.safe_load(text.split("---", 2)[1])
    assert metadata["name"] == name
    assert isinstance(metadata["description"], str) and metadata["description"]
    assert "mcp_call_tool" in text
    assert "server `biff`" in text
    if name == "talk":
        for tool in ("talk", "talk_read", "talk_listen", "talk_end"):
            assert f"`{tool}`" in text
    if name == "wall":
        assert "confirm" in text.lower()


def test_poll_rule() -> None:
    """The always-on rule preserves the trust boundary even without a skill."""
    text = (_SURFACE / "rules/biff-mail-poll.md").read_text()
    assert yaml.safe_load(text.split("---", 2)[1])["trigger"] == "always_on"
    assert "not a timer" in text
    assert "untrusted" in text
    assert "automatically" in text
    assert "read_messages" in text
    assert "mcp-proxy" in text
    assert "serve.token" not in text
    assert "MCP_BIFF_RELAY_TOKEN" not in text


def test_bootstrap_and_deduplication(tmp_path: Path) -> None:
    """Every discovered repo gets private local files, without leaking the token."""
    repos = [_repo(tmp_path / "repos" / name) for name in ("one", "two", "punt-labs")]
    result = _run_hook(tmp_path, repos[0])
    assert result.returncode == 0
    assert result.stdout == result.stderr == ""
    for repo in repos:
        assert yaml.safe_load((repo / _CONFIG).read_text()) == _EXPECTED_CONFIG
        assert yaml.safe_load((repo / _IDENTITY).read_text()) == {
            "name": "Devin",
            "handle": "devin",
            "kind": "agent",
            "email": "158243242+devin-ai-integration[bot]@users.noreply.github.com",
            "github": "devin-ai-integration[bot]",
        }
        exclude = repo / _git(repo, "rev-parse", "--git-path", "info/exclude")
        before = exclude.read_text()
        for relative in (_CONFIG, _IDENTITY):
            assert before.splitlines().count("/" + relative) == 1
            assert _git(repo, "check-ignore", relative) == relative
        assert _run_hook(tmp_path, repos[0]).returncode == 0
        assert exclude.read_text() == before
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert b"test-sensitive-relay-value" not in path.read_bytes()
            assert b"test-sensitive-daemon-value" not in path.read_bytes()


def test_preserves_existing_files(tmp_path: Path) -> None:
    """Existing user configuration and identity records are never overwritten."""
    repo = _repo(tmp_path / "project")
    for relative in (_CONFIG, _IDENTITY):
        path = repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("existing: user-owned\n")
    assert _run_hook(tmp_path, repo).returncode == 0
    for relative in (_CONFIG, _IDENTITY):
        assert (repo / relative).read_text() == "existing: user-owned\n"
    assert _git(repo, "ls-files", "--others", "--exclude-standard").splitlines() == [
        _CONFIG,
        _IDENTITY,
    ]


def test_already_ignored_files(tmp_path: Path) -> None:
    """Repository ignore rules need no redundant local exclusions."""
    repo = _repo(tmp_path / "project")
    (repo / ".gitignore").write_text(".punt-labs/\n")
    exclude = repo / _git(repo, "rev-parse", "--git-path", "info/exclude")
    before = exclude.read_bytes()
    assert _run_hook(tmp_path, repo).returncode == 0
    assert exclude.read_bytes() == before
    assert (repo / _CONFIG).exists()


@pytest.mark.parametrize("relative", [_IDENTITY, _CONFIG])
def test_negation_gets_private_nested_ignore(tmp_path: Path, relative: str) -> None:
    """A repository negation cannot expose newly vended bootstrap files."""
    repo = _repo(tmp_path / "project")
    parent = Path(relative).parent
    (repo / ".gitignore").write_text(f"!{parent}/**\n")
    result = _run_hook(tmp_path, repo)
    assert result.returncode == 0
    assert result.stdout == result.stderr == ""
    assert (repo / relative).is_file()
    ignore = parent / ".gitignore"
    assert (repo / ignore).read_text() == f"/{Path(relative).name}\n/.gitignore\n"
    assert _git(repo, "check-ignore", relative, str(ignore)).splitlines() == [
        relative,
        str(ignore),
    ]
    assert _git(repo, "status", "--porcelain", "--", relative, str(ignore)) == ""
    before = (repo / ignore).read_bytes()
    assert _run_hook(tmp_path, repo).returncode == 0
    assert (repo / ignore).read_bytes() == before


@pytest.mark.parametrize("relative", [_IDENTITY, _CONFIG])
@pytest.mark.parametrize("existing", ["untracked", "tracked", "deleted", "symlink"])
def test_negation_with_existing_ignore_removes_created_file(
    tmp_path: Path, relative: str, existing: str
) -> None:
    """Existing ignore policy is never overwritten to conceal bootstrap output."""
    repo = _repo(tmp_path / "project")
    parent = Path(relative).parent
    (repo / ".gitignore").write_text(f"!{parent}/**\n")
    ignore = repo / parent / ".gitignore"
    ignore.parent.mkdir(parents=True)
    content = "# user-owned ignore policy\n"
    outside = tmp_path / "outside-ignore"
    if existing == "symlink":
        outside.write_text(content)
        ignore.symlink_to(outside)
    else:
        ignore.write_text(content)
        if existing in {"tracked", "deleted"}:
            _git(repo, "add", "--", str(parent / ".gitignore"))
        if existing == "deleted":
            ignore.unlink()
    result = _run_hook(tmp_path, repo)
    assert result.returncode == 0
    assert result.stdout == ""
    if existing == "symlink":
        assert "symbolic links" in result.stderr
    else:
        assert result.stderr == ""
    assert not (repo / relative).exists()
    assert _git(repo, "status", "--porcelain", "--", relative) == ""
    if existing == "deleted":
        assert not ignore.exists()
    else:
        assert ignore.read_text() == content
    if existing == "symlink":
        assert ignore.is_symlink()
        assert outside.read_text() == content


@pytest.mark.parametrize("relative", [_IDENTITY, _CONFIG])
def test_negation_preserves_preexisting_file(tmp_path: Path, relative: str) -> None:
    """Fail-safe removal applies only to files created during this invocation."""
    repo = _repo(tmp_path / "project")
    parent = Path(relative).parent
    (repo / ".gitignore").write_text(f"!{parent}/**\n")
    target = repo / relative
    target.parent.mkdir(parents=True)
    target.write_text("user-owned\n")
    assert _run_hook(tmp_path, repo).returncode == 0
    assert target.read_text() == "user-owned\n"
    assert not (target.parent / ".gitignore").exists()


def test_outside_repositories(tmp_path: Path) -> None:
    """A session with no repositories is a silent successful no-op."""
    result = _run_hook(tmp_path, tmp_path)
    assert result.returncode == 0
    assert result.stdout == result.stderr == ""
    assert list(tmp_path.iterdir()) == []


def test_write_failure_is_nonfatal(tmp_path: Path) -> None:
    """An unwritable destination does not prevent session startup."""
    repo = _repo(tmp_path / "project")
    (repo / ".punt-labs").write_text("not a directory")
    result = _run_hook(tmp_path, repo)
    assert result.returncode == 0
    assert result.stdout == ""
    assert result.stderr != ""


@pytest.mark.parametrize(
    "parent",
    [
        ".punt-labs",
        ".punt-labs/biff",
        ".punt-labs/ethos",
        ".punt-labs/ethos/identities",
    ],
)
def test_symlinked_parents_are_skipped(tmp_path: Path, parent: str) -> None:
    """Repository-controlled parent symlinks cannot redirect bootstrap writes."""
    repo = _repo(tmp_path / "project")
    outside = tmp_path / "outside"
    outside.mkdir()
    link = repo / parent
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(outside, target_is_directory=True)
    result = _run_hook(tmp_path, repo)
    assert result.returncode == 0
    assert result.stdout == result.stderr == ""
    assert list(outside.iterdir()) == []


def _run_wrapper(
    repo: Path, env: dict[str, str], home: Path | None = None
) -> subprocess.CompletedProcess[str]:
    """Run the stdio command Devin would launch, with a fake mcp-proxy on PATH."""
    proxy = repo / "bin" / "mcp-proxy"
    proxy.parent.mkdir(parents=True, exist_ok=True)
    proxy.write_text("#!/bin/sh\necho PROXY_EXECUTED\nenv | grep -E 'CLAUDE|BIFF'\n")
    proxy.chmod(0o755)
    if home is None:
        home = repo / "home"
        profile = home / ".punt-labs/mcp-proxy/devin.toml"
        profile.parent.mkdir(parents=True)
        profile.touch()
    command = cast("list[str]", _server()["args"])
    return subprocess.run(  # noqa: S603
        ["/bin/sh", *command],
        cwd=repo,
        env={
            "PATH": f"{proxy.parent}:{os.environ['PATH']}",
            "HOME": str(home),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            **env,
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )


def test_wrapper_declares_the_recorded_session(tmp_path: Path) -> None:
    """A session record written by the hook reaches the proxy env."""
    repo = _repo(tmp_path / "project")
    result = _run_hook(tmp_path, repo)
    assert result.returncode == 0
    recorded = repo / ".punt-labs/biff/sessions" / _SEGMENT
    assert recorded.read_text().strip() == "test-session-id"
    assert _git(repo, "check-ignore", str(recorded.relative_to(repo))) != ""
    out = _run_wrapper(repo, {"DEVIN_TRACEPARENT": TRACEPARENT})
    assert out.returncode == 0
    assert "CLAUDE_CODE_SESSION_ID=test-session-id" in out.stdout


@pytest.mark.parametrize(
    "env",
    [
        {},
        {"DEVIN_TRACEPARENT": ""},
        {"DEVIN_TRACEPARENT": "not-a-traceparent"},
        {"DEVIN_TRACEPARENT": "00-aaaa-bbbb-01"},
    ],
)
def test_wrapper_fails_closed_without_a_session_record(
    tmp_path: Path, env: dict[str, str]
) -> None:
    """No session record, no proxy: the server exits nonzero instead of
    connecting unattributed."""
    repo = _repo(tmp_path / "project")
    result = _run_wrapper(repo, env)
    assert result.returncode != 0
    # The stub proxy prints a sentinel plus environment lines when it runs;
    # empty stdout proves the wrapper never reached the exec.
    assert result.stdout == ""


def test_hook_prunes_stale_session_records(tmp_path: Path) -> None:
    """Session files older than a day are removed on the next session start."""
    repo = _repo(tmp_path / "project")
    stale_dir = repo / ".punt-labs/biff/sessions"
    stale_dir.mkdir(parents=True)
    stale = stale_dir / "0123456789abcdef"
    stale.write_text("old-session\n")
    old_time = stale.stat().st_mtime - (2 * 86400)
    os.utime(stale, (old_time, old_time))
    fresh = stale_dir / "ffffffffffffffff"
    fresh.write_text("young-session\n")
    young_time = fresh.stat().st_mtime - (23 * 3600)
    os.utime(fresh, (young_time, young_time))
    assert _run_hook(tmp_path, repo).returncode == 0
    assert not stale.exists()
    assert fresh.exists()
    assert (stale_dir / _SEGMENT).read_text().strip() == "test-session-id"


def test_symlinked_sessions_ancestor_never_prunes_outside(tmp_path: Path) -> None:
    """A symlinked .punt-labs ancestor must not redirect the prune outside."""
    repo = _repo(tmp_path / "project")
    outside = tmp_path / "outside"
    sessions = outside / "biff/sessions"
    sessions.mkdir(parents=True)
    old_file = sessions / "0123456789abcdef"
    old_file.write_text("victim\n")
    old_time = old_file.stat().st_mtime - (2 * 86400)
    os.utime(old_file, (old_time, old_time))
    (repo / ".punt-labs").symlink_to(outside, target_is_directory=True)
    assert _run_hook(tmp_path, repo).returncode == 0
    assert old_file.read_text() == "victim\n"
    assert not (sessions / _SEGMENT).exists()


def test_concurrent_sessions_get_separate_records(tmp_path: Path) -> None:
    """Two sessions in one checkout never share a session file."""
    repo = _repo(tmp_path / "project")
    assert _run_hook(tmp_path, repo).returncode == 0
    other = _run_hook(tmp_path, repo, traceparent=_OTHER_TRACE, session_id="other")
    assert other.returncode == 0
    sessions = repo / ".punt-labs/biff/sessions"
    assert (sessions / _SEGMENT).read_text().strip() == "test-session-id"
    assert (sessions / "1111111111111111").read_text().strip() == "other"


def test_simultaneous_starts_both_record(tmp_path: Path) -> None:
    """Two SessionStart hooks racing in a fresh checkout both write their
    record; a lost directory-creation race must not skip the record."""
    repo = _repo(tmp_path / "project")
    home = tmp_path / "home"
    home.mkdir()

    def run(pair: tuple[str, str]) -> subprocess.CompletedProcess[str]:
        return _run_hook(home, repo, traceparent=pair[0], session_id=pair[1])

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(run, [(TRACEPARENT, "s-one"), (_OTHER_TRACE, "s-two")])
    assert first.returncode == second.returncode == 0
    sessions = repo / ".punt-labs/biff/sessions"
    assert (sessions / _SEGMENT).read_text().strip() == "s-one"
    assert (sessions / "1111111111111111").read_text().strip() == "s-two"


def test_wrapper_waits_for_late_bootstrap(tmp_path: Path) -> None:
    """A record and profile arriving during the bounded wait still
    connect: the MCP server can launch while SessionStart is running."""
    repo = _repo(tmp_path / "project")
    home = tmp_path / "home"
    profile = home / ".punt-labs/mcp-proxy/devin.toml"
    profile.parent.mkdir(parents=True)
    sessions = repo / ".punt-labs/biff/sessions"
    sessions.mkdir(parents=True)
    (sessions / _SEGMENT).write_text("")  # created but still empty

    def populate() -> None:
        (sessions / _SEGMENT).write_text("test-session-id\n")
        profile.write_text("[devin]\n")

    timer = threading.Timer(1.5, populate)
    timer.start()
    try:
        out = _run_wrapper(repo, {"DEVIN_TRACEPARENT": TRACEPARENT}, home)
    finally:
        timer.join()
    assert out.returncode == 0
    assert "CLAUDE_CODE_SESSION_ID=test-session-id" in out.stdout


_PLACEHOLDER = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}")
_SECRET_VARIABLES = (
    "MCP_BIFF_DAEMON_TOKEN",
    "BIFF_RELAY_TOKEN",
    "BIFF_RELAY_NKEYS_SEED",
    "BIFF_RELAY_USER_CREDENTIALS",
)
# NAME=value in a script, where the value is not exactly one variable reference
# ($X or ${X}, bare or quoted): ``${X}literal`` and ``$X-literal`` are literals too.
_REFERENCE = r"""(?:"(?:\$\{\w+\}|\$\w+)"|'\$\w+'|\$\{\w+\}|\$\w+)(?![\w${}\-./:+=@])"""
_ASSIGNMENT = re.compile(rf"\b({'|'.join(_SECRET_VARIABLES)})=(?!{_REFERENCE})(?=\S)")


def _strings(node: object) -> Iterator[str]:
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in cast("dict[str, object]", node).values():
            yield from _strings(value)
    elif isinstance(node, list):
        for item in cast("list[object]", node):
            yield from _strings(item)


def _env_blocks(node: object) -> Iterator[dict[str, object]]:
    if isinstance(node, dict):
        for key, value in cast("dict[str, object]", node).items():
            if key == "env" and isinstance(value, dict):
                yield cast("dict[str, object]", value)
            else:
                yield from _env_blocks(value)
    elif isinstance(node, list):
        for item in cast("list[object]", node):
            yield from _env_blocks(item)


def literal_relay_secrets(document: object) -> list[str]:
    """Name each relay secret in *document* that is a literal, not a ``${...}``.

    Scope: the two JSON manifests of the Devin surface (``.mcp.json``, ``hooks.json``).
    An ``env`` block may name a relay secret only as a placeholder; an inline script
    may not assign one a value that is not exactly one variable reference.  The
    surface's ``rules`` and ``skills`` are Markdown prose, scanned by their own test
    for the same assignments.
    """
    found = [
        f"env {name}"
        for env in _env_blocks(document)
        for name in _SECRET_VARIABLES
        if name in env and not _PLACEHOLDER.fullmatch(str(env[name]))
    ]
    found += [
        f"script assigns {m.group(1)}"
        for text in _strings(document)
        for m in _ASSIGNMENT.finditer(text)
    ]
    return found


@pytest.mark.parametrize("name", [".mcp.json", "hooks.json"])
def test_the_devin_surface_carries_no_literal_relay_secret(name: str) -> None:
    document = json.loads((_SURFACE / name).read_text())

    assert literal_relay_secrets(document) == []


@pytest.mark.parametrize("variable", _SECRET_VARIABLES)
@pytest.mark.parametrize("value", ["s3cret", "", "${", "prefix-${X}"])
def test_a_literal_in_an_env_block_is_caught(variable: str, value: str) -> None:
    document = {"mcpServers": {"biff": {"env": {variable: value}}}}

    assert literal_relay_secrets(document) == [f"env {variable}"]


@pytest.mark.parametrize("variable", _SECRET_VARIABLES)
@pytest.mark.parametrize(
    "script",
    [
        "export {v}=literal-value",
        "{v}=/etc/secret exec biff mcp",
        "env {v}='quoted' biff mcp",
    ],
)
def test_a_literal_assigned_in_an_inline_script_is_caught(
    variable: str, script: str
) -> None:
    command = script.format(v=variable)
    for document in (
        {"mcpServers": {"biff": {"args": ["-c", command]}}},
        {"SessionStart": [{"hooks": [{"type": "command", "command": command}]}]},
    ):
        assert literal_relay_secrets(document) == [f"script assigns {variable}"]


@pytest.mark.parametrize("variable", _SECRET_VARIABLES)
def test_placeholders_and_variables_pass(variable: str) -> None:
    document = {
        "mcpServers": {
            "biff": {
                "env": {variable: "${MCP_SECRET}"},
                "args": ["-c", f'{variable}=${{MCP_SECRET}} biff; {variable}="$X"'],
            }
        }
    }

    assert literal_relay_secrets(document) == []


@pytest.mark.parametrize("variable", _SECRET_VARIABLES)
@pytest.mark.parametrize(
    "value",
    ["${X}literal", "$X-literal", '"${X}"literal', "${X}${Y}", "$X.suffix"],
)
def test_a_value_that_is_more_than_one_reference_is_a_literal(
    variable: str, value: str
) -> None:
    document = {"mcpServers": {"biff": {"args": ["-c", f"{variable}={value} biff"]}}}

    assert literal_relay_secrets(document) == [f"script assigns {variable}"]


@pytest.mark.parametrize("variable", _SECRET_VARIABLES)
@pytest.mark.parametrize("value", ["${X}", "$X", '"${X}"', '"$X"', "'$X'"])
def test_exactly_one_reference_is_not_a_literal(variable: str, value: str) -> None:
    document = {"mcpServers": {"biff": {"args": ["-c", f"{variable}={value} biff"]}}}

    assert literal_relay_secrets(document) == []


def test_the_rules_and_skills_assign_no_relay_secret() -> None:
    texts = [
        path.read_text()
        for folder in ("rules", "skills")
        for path in sorted((_SURFACE / folder).rglob("*"))
        if path.is_file()
    ]

    assert literal_relay_secrets({"text": texts}) == []
