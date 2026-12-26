"""Structural and isolated bootstrap checks for the Devin plugin surface."""

from __future__ import annotations

import ast
import fcntl
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, cast
from unittest.mock import patch

import pytest
import yaml

from biff.client.session_handle import SessionHandleStore
from biff.wire.session_routing import SessionRouting

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterator

_SURFACE = Path(__file__).resolve().parent.parent / "plugins/devin"
_CONFIG = ".punt-labs/biff/config.local.yaml"
_IDENTITY = ".punt-labs/ethos/identities/devin.yaml"
_SESSIONS = ".punt-labs/biff/devin"
_PROFILE = ".punt-labs/mcp-proxy/devin.toml"
_FIRST = "biff.v1." + "1" * 48
_SECOND = "biff.v1." + "2" * 48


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


def _snapshot(repo: Path) -> dict[Path, bytes]:
    return {
        file.relative_to(repo): file.read_bytes()
        for file in repo.rglob("*")
        if file.is_file()
    }


@pytest.mark.usefixtures("proxy")
def test_explicit_checkout_only(tmp_path: Path) -> None:
    project = _repo(tmp_path / "repos" / 'selected "tree"')
    enabled = project / ".punt-labs/local/biff/enabled"
    enabled.parent.mkdir(parents=True)
    enabled.touch()
    child = project / "subdir"
    child.mkdir()
    sibling = _repo(tmp_path / "repos/punt-labs")
    (sibling / ".punt-labs/biff").mkdir(parents=True)
    (sibling / ".punt-labs/biff/enabled").touch()
    before = _snapshot(tmp_path)
    result = _run_hook(tmp_path, child)
    assert result.returncode == 0
    assert not result.stderr
    assert "unavailable" in result.stdout
    assert json.loads((tmp_path / "startup.json").read_text()) == {
        "session_id": "test-session-id",
        "cwd": str(project),
        "expected_session_key": SessionRouting("test-session-id").session_key("devin"),
    }
    after = _snapshot(tmp_path)
    assert {path: after[path] for path in before} == before
    assert not (project / _IDENTITY).exists()
    assert not (sibling / _CONFIG).exists()
    assert not (sibling / _IDENTITY).exists()
    assert not (project / _CONFIG).exists()


@pytest.mark.parametrize("marker", ["biff/opt-out", "local/biff/disabled", "absent"])
def test_inactive_never_enrolls(tmp_path: Path, marker: str) -> None:
    repo = _repo(tmp_path / "repos/untrusted")
    if marker != "absent":
        for name in ("biff/enabled", marker):
            path = repo / ".punt-labs" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
    before = _snapshot(tmp_path)
    result = _run_hook(tmp_path, repo)
    assert _snapshot(tmp_path) == before
    assert result.returncode == 0
    assert "biff" in result.stderr


TRACEPARENT = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"

_SEGMENT = "00f067aa0ba902b7"

_OTHER_TRACE = "00-4bf92f3577b34da6a3ce929d0e0e4736-1111111111111111-01"


@pytest.fixture
def proxy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "bin"
    directory.mkdir()
    stub_attachment(directory)
    exe = directory / "mcp-proxy"
    exe.write_text(
        '#!/bin/sh\n[ "$1 $2" = "--config devin" ] || exit 2\n'
        'if [ "$4" = session-start ]; then cat >"$HOME/startup.json"; exit; fi\n'
        'if [ "$3" = "--hook" ]; then cat; else echo "$CLAUDE_CODE_SESSION_ID"; fi\n'
    )
    exe.chmod(0o700)
    node = directory / "node"
    node.write_text('#!/bin/sh\ntouch "$HOME/woke"\n')
    node.chmod(0o700)
    monkeypatch.setenv("PATH", f"{directory}:{os.environ['PATH']}")
    return tmp_path


def stub_attachment(directory: Path) -> None:
    """Stand in for the installed Biff environment in proxy-only tests."""
    (directory / "biff").write_text("#!/bin/sh\nexit 1\n")
    (directory / "biff").chmod(0o700)
    python = directory / "python"
    python.write_text(
        '#!/bin/sh\n[ "$1" = -I ] && [ "${2##*/}" = biff_attach.py ] || exit 1\n'
        'printf "%s\\n" "$3" "$4" >"$HOME/attached"\n'
    )
    python.chmod(0o700)


def _run_hook(
    home: Path,
    project: Path,
    *,
    traceparent: str = TRACEPARENT,
    session_id: str = "test-session-id",
    event: str = "SessionStart",
    payload: str | None = None,
    cwd: Path | None = None,
    no_home: bool = False,
    relay_token: str = "",
    declared: str = "",
) -> subprocess.CompletedProcess[str]:
    hooks = json.loads((_SURFACE / "hooks.json").read_text())
    command = hooks[event][0]["hooks"][0]["command"]
    return subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", command],
        env={
            "PATH": os.environ["PATH"],
            "HOME": "" if no_home else str(home),
            "DEVIN_PROJECT_DIR": str(project),
            "DEVIN_PLUGIN_ROOT": str(_SURFACE),
            "DEVIN_TRACEPARENT": traceparent,
            "GIT_CEILING_DIRECTORIES": str(home.parent),
            **({"BIFF_RELAY_TOKEN": relay_token} if relay_token else {}),
            "MCP_BIFF_DAEMON_TOKEN": "test-sensitive-daemon-value",
            **({"BIFF_DEVIN_CHECKOUT": declared} if declared else {}),
        },
        cwd=cwd or project,
        input=payload
        or json.dumps({"session_id": session_id, "hook_event_name": event}),
        text=True,
        capture_output=True,
        timeout=15,
    )


def _stdio(
    home: Path, cwd: Path, trace: str = TRACEPARENT, *, declared: str = ""
) -> subprocess.CompletedProcess[str]:
    server = json.loads((_SURFACE / ".mcp.json").read_text())["mcpServers"]["biff"]
    assert server["command"] == "python3"
    args = [s.replace("${CLAUDE_PLUGIN_ROOT}", str(_SURFACE)) for s in server["args"]]
    return subprocess.run(  # noqa: S603
        [sys.executable, *args],
        cwd=cwd,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(home),
            "DEVIN_TRACEPARENT": trace,
            "CLAUDE_CODE_SESSION_ID": "do-not-inherit",
            "GIT_CEILING_DIRECTORIES": str(home.parent),
            **({"BIFF_DEVIN_CHECKOUT": declared} if declared else {}),
        },
        text=True,
        capture_output=True,
        timeout=15,
    )


def _enabled(path: Path) -> Path:
    repo = _repo(path)
    directory = repo / ".punt-labs/biff"
    directory.mkdir(parents=True)
    (directory / "enabled").touch()
    return repo


def declare_agent(root: Path) -> None:
    identity = root / _IDENTITY
    identity.parent.mkdir(parents=True, exist_ok=True)
    identity.write_text("kind: agent\nhandle: devin\nname: Devin\n")


@pytest.mark.parametrize("kind", ["human", "linked"])
async def test_devin_attach_requires_local_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    script = runpy.run_path(str(_SURFACE / "scripts/biff_attach.py"))
    attach = cast("Callable[[str, str], Awaitable[None]]", script["attach"])
    root = _enabled(tmp_path / "repo")
    monkeypatch.chdir(root)
    identity = root / _IDENTITY
    identity.parent.mkdir(parents=True)
    if kind == "linked":
        source = tmp_path / "other.yaml"
        source.write_text("kind: agent\nhandle: devin\nname: Devin\n")
        identity.symlink_to(source)
    else:
        identity.write_text("kind: human\nhandle: devin\nname: User\n")
    with pytest.raises(SystemExit) as error:
        await attach("not-an-agent", "11")
    assert error.value.code == 2


def test_installed_python_from_launcher(proxy: Path) -> None:
    root = _enabled(proxy / "repo")
    directory = proxy / "bin"
    interpreter = directory / "python3.13"
    (directory / "python").rename(interpreter)
    (directory / "biff").write_text(f"#!{interpreter}\n")
    _run_hook(proxy, root)
    assert (proxy / "attached").is_file()


async def test_old_client_refuses_before_connecting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _enabled(tmp_path / "repo")
    declare_agent(root)
    monkeypatch.chdir(root)
    with patch("biff.client.identity.ClientIdentity", object):
        script = runpy.run_path(str(_SURFACE / "scripts/biff_attach.py"))
    attach = cast("Callable[[str, str], Awaitable[None]]", script["attach"])
    with (
        patch("biff.client.connection.DaemonClient.connect") as connect,
        pytest.raises(SystemExit) as error,
    ):
        await attach("fresh", "11")
    assert error.value.code == 4
    connect.assert_not_called()


def test_start_reports_incompatible_client_without_end_hook(proxy: Path) -> None:
    root = _enabled(proxy / "repo")
    (proxy / "bin/python").write_text("#!/bin/sh\nexit 4\n")
    (proxy / "bin/mcp-proxy").write_text('#!/bin/sh\ntouch "$HOME/contacted"\n')
    result = _run_hook(proxy, root)
    assert "Biff mailbox unavailable" in result.stdout
    assert "install matching Biff packages" in result.stdout
    assert not (proxy / "contacted").exists()


def test_start_checks_handle_parent_before_attachment(proxy: Path) -> None:
    root = _enabled(proxy / "repo")
    outside = proxy / "outside"
    outside.mkdir()
    link = proxy / ".punt-labs/biff/sessions/test-session-id"
    for directory in reversed(link.parents):
        if directory.is_relative_to(proxy):
            directory.mkdir(mode=0o700, exist_ok=True)
    link.symlink_to(outside, target_is_directory=True)
    _run_hook(proxy, root)
    assert not (proxy / "attached").exists()
    assert not list(outside.iterdir())


def test_session_lifetime_and_concurrent_launchers(proxy: Path) -> None:
    root = _enabled(proxy / "tree")
    _register(proxy, "one")
    _register(proxy, "two", "1111111111111111")
    (root / ".punt-labs/biff/wake").touch()
    before = _snapshot(root)
    with ThreadPoolExecutor(max_workers=4) as pool:
        launchers = [
            pool.submit(_stdio, proxy, root, trace)
            for trace in (TRACEPARENT, _OTHER_TRACE)
        ]
        time.sleep(0.25)
        first = pool.submit(_run_hook, proxy, root, session_id="one")
        second = pool.submit(
            _run_hook, proxy, root, traceparent=_OTHER_TRACE, session_id="two"
        )
        for started in (first, second):
            assert not started.result().stderr
        assert [p.result().stdout.strip() for p in launchers] == [_FIRST, _SECOND]
    assert not (proxy / "woke").exists()
    assert _snapshot(root) == before
    for path in [proxy / _PROFILE, *(proxy / _SESSIONS).iterdir()]:
        assert path.stat().st_mode & 0o777 == 0o600
        assert b"test-sensitive" not in path.read_bytes()
    assert (proxy / _SESSIONS).stat().st_mode & 0o777 == 0o700
    assert not _run_hook(proxy, root, session_id="one").stderr
    assert not _run_hook(proxy, root, session_id="other").stdout
    assert not _run_hook(proxy, root, event="SessionEnd", session_id="two").stdout
    assert _stdio(proxy, root).stdout.strip() == _FIRST
    assert _run_hook(proxy, root, event="SessionEnd", session_id="one").stdout
    assert not (proxy / _SESSIONS / _SEGMENT).exists()
    assert not (proxy / _SESSIONS / f"{_SEGMENT}.registration").exists()
    assert not _run_hook(proxy, root, event="SessionEnd", session_id="one").stdout
    assert _stdio(proxy, root, _OTHER_TRACE).stdout.strip() == _SECOND


def test_hooks_distinguish_runs_of_the_same_session(proxy: Path) -> None:
    root = _enabled(proxy / "repo")
    binary = proxy / "bin/mcp-proxy"
    recorder = """#!/bin/sh
printf "%s" "$CLAUDE_PID" >"$HOME/pid"
if [ "$4" = session-start ]; then
  printf '{"registered":true,"registration":"biff.v1.%048d"}\\n' 1
else cat "$HOME/pid"; fi
"""
    _register(proxy)
    binary.write_text(recorder)
    _run_hook(proxy, root)
    first = (proxy / "pid").read_text()
    _register(proxy, segment="1111111111111111")
    binary.write_text(recorder)
    _run_hook(proxy, root, traceparent=_OTHER_TRACE)
    second = (proxy / "pid").read_text()
    assert first.isdecimal() and second.isdecimal() and first != second
    assert _run_hook(proxy, root, event="SessionEnd").stdout == first
    for event in ("UserPromptSubmit", "SessionEnd"):
        result = _run_hook(proxy, root, event=event, traceparent=_OTHER_TRACE)
        assert result.stdout == second


def test_prompt_names_the_event_without_forwarding_input(proxy: Path) -> None:
    root = _enabled(proxy / "repo")
    _register(proxy)
    assert _run_hook(proxy, root).stdout
    payload = json.dumps(
        {
            "session_id": "test-session-id",
            "hook_event_name": "PostToolUse",
            "prompt": "private prompt",
            "expected_session_key": "other:wrong",
            "tool_input": {"user": "other"},
        }
    )
    result = _run_hook(proxy, root, event="UserPromptSubmit", payload=payload)
    assert json.loads(result.stdout) == {
        "cwd": str(root),
        "session_id": "test-session-id",
        "hook_event_name": "UserPromptSubmit",
        "arrival_source": "live",
        "expected_session_key": SessionRouting("test-session-id").session_key("devin"),
    }


@pytest.mark.skipif(shutil.which("mcp-proxy") is None, reason="requires mcp-proxy")
def test_prompt_with_installed_proxy_and_no_daemon(
    proxy: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _enabled(proxy / "repo")
    _register(proxy)
    assert _run_hook(proxy, root).stdout
    monkeypatch.setenv("PATH", os.environ["PATH"].removeprefix(f"{proxy}/bin:"))
    result = _run_hook(proxy, root, event="UserPromptSubmit")
    assert "unavailable" in result.stdout
    assert str(proxy) not in result.stdout + result.stderr
    assert "test-sensitive" not in result.stdout + result.stderr


def test_failed_prompt_check_discards_partial_output(proxy: Path) -> None:
    root = _enabled(proxy / "repo")
    _register(proxy)
    assert _run_hook(proxy, root).stdout
    binary = proxy / "bin/mcp-proxy"
    binary.write_text("#!/bin/sh\necho partial\necho private-detail >&2\nexit 1\n")
    result = _run_hook(proxy, root, event="UserPromptSubmit")
    assert result.returncode == 0
    assert "partial" not in result.stdout
    assert "private-detail" not in result.stdout + result.stderr
    notice = json.loads(result.stdout)["hookSpecificOutput"]
    assert notice["hookEventName"] == "UserPromptSubmit"
    assert "unavailable" in notice["additionalContext"]
    assert "retry" in notice["additionalContext"]
    assert not _run_hook(proxy, root, event="UserPromptSubmit", session_id="two").stdout
    assert not _run_hook(proxy, root, event="SessionEnd").stdout


def test_publication_finishes_during_validation(
    proxy: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _enabled(proxy / "repo")
    assert _run_hook(proxy, root).stdout
    profile = proxy / _PROFILE
    temporary = profile.with_suffix(".tmp")
    temporary.hardlink_to(profile)
    script = runpy.run_path(str(_SURFACE / "scripts/biff_session.py"))
    read = cast("Callable[[Path], bytes]", script["read_private"])
    original = os.fstat

    def finish_publication(fd: int) -> os.stat_result:
        info = original(fd)
        if info.st_nlink == 2 and info.st_ino == profile.stat().st_ino:
            temporary.unlink()
        return info

    with monkeypatch.context() as patch:
        patch.setattr(os, "fstat", finish_publication)
        assert read(profile) == profile.read_bytes()
    temporary.hardlink_to(profile)
    assert _stdio(proxy, root).returncode != 0
    assert temporary.samefile(profile)


def test_retire_after_disable_relays_only_matching_end(proxy: Path) -> None:
    root = _enabled(proxy / "repo")
    assert _run_hook(proxy, root).stdout
    record = proxy / _SESSIONS / _SEGMENT
    assert record.exists()
    (root / ".punt-labs/biff/opt-out").touch()
    assert not _run_hook(proxy, root, event="UserPromptSubmit").stdout
    assert _stdio(proxy, root).returncode != 0
    assert not _run_hook(proxy, root, event="SessionEnd", session_id="two").stdout
    assert record.exists()
    end = _run_hook(proxy, root, event="SessionEnd")
    assert json.loads(end.stdout) == {
        "cwd": str(root),
        "session_id": "test-session-id",
        "expected_session_key": SessionRouting("test-session-id").session_key("devin"),
    }
    assert not record.exists()
    assert not _run_hook(proxy, root, event="SessionEnd").stdout


def test_end_cannot_erase_replacement_during_relay(proxy: Path) -> None:
    root = _enabled(proxy / "repo")
    assert _run_hook(proxy, root).stdout
    record = proxy / _SESSIONS / _SEGMENT
    replacement = record.with_suffix(".next")
    replacement.write_text(json.dumps({"root": str(root), "session_id": "next"}))
    replacement.chmod(0o600)
    binary = proxy / "bin/mcp-proxy"
    binary.write_text(
        '#!/bin/sh\nif [ "$4" = session-end ]; then\n'
        f'  record="$HOME/{_SESSIONS}/{_SEGMENT}"\n'
        '  mv "$record.next" "$record"\n'
        "  cat\n"
        'else echo "$CLAUDE_CODE_SESSION_ID"\nfi\n'
    )
    assert _run_hook(proxy, root, event="SessionEnd").stdout
    assert json.loads(record.read_text())["session_id"] == "next"
    _register(proxy, "next")
    start = _run_hook(proxy, root, session_id="next")
    assert "Check /biff:status before" in start.stdout
    assert _stdio(proxy, root).stdout.strip() == _FIRST


def test_expired_record_only_allows_matching_local_retirement(proxy: Path) -> None:
    root = _enabled(proxy / "repo")
    assert _run_hook(proxy, root).stdout
    record = proxy / _SESSIONS / _SEGMENT
    ago = time.time() - 90000
    os.utime(record, (ago, ago))
    modified = record.stat().st_mtime_ns
    assert not _run_hook(proxy, root).stdout
    prompt = _run_hook(proxy, root, event="UserPromptSubmit")
    notice = json.loads(prompt.stdout)["hookSpecificOutput"]
    assert notice["hookEventName"] == "UserPromptSubmit"
    assert "expired" in notice["additionalContext"]
    assert "restart Devin" in notice["additionalContext"]
    assert str(root) not in prompt.stdout and "test-session-id" not in prompt.stdout
    assert not _run_hook(proxy, root, event="UserPromptSubmit", session_id="two").stdout
    assert record.stat().st_mtime_ns == modified
    assert _stdio(proxy, root).returncode != 0
    assert not _run_hook(proxy, root, event="SessionEnd", session_id="two").stdout
    assert record.exists()
    assert not _run_hook(proxy, root, event="SessionEnd").stdout
    assert not record.exists()


def _without_proxy(proxy: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tools = proxy / "without-proxy"
    tools.mkdir()
    for name in ("git", "python3"):
        binary = shutil.which(name)
        assert binary
        (tools / name).symlink_to(binary)
    monkeypatch.setenv("PATH", str(tools))


def test_prompt_without_proxy(proxy: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _enabled(proxy / "repo")
    _register(proxy)
    assert _run_hook(proxy, root).stdout
    _without_proxy(proxy, monkeypatch)
    assert not _run_hook(proxy, root, event="UserPromptSubmit", session_id="two").stdout
    result = _run_hook(proxy, root, event="UserPromptSubmit")
    assert result.returncode == 0
    assert "unavailable" in result.stdout and "retry" in result.stdout
    assert "mcp-proxy" in result.stderr
    assert str(proxy) not in result.stdout + result.stderr


def test_retire_without_proxy(proxy: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _enabled(proxy / "repo")
    assert _run_hook(proxy, root).stdout
    _without_proxy(proxy, monkeypatch)
    result = _run_hook(proxy, root, event="SessionEnd")
    assert not (proxy / _SESSIONS / _SEGMENT).exists()
    assert result.stderr


def test_writable_home_cannot_supply_state(proxy: Path) -> None:
    root = _enabled(proxy / "repo")
    proxy.chmod(0o777)
    assert not _run_hook(proxy, root).stdout
    assert not (proxy / _PROFILE).exists()


@pytest.mark.parametrize(
    "folder", [_SESSIONS, ".punt-labs/biff", ".punt-labs/mcp-proxy"]
)
def test_untrusted_state_directory_after_start(proxy: Path, folder: str) -> None:
    root = _enabled(proxy / "repo")
    assert _run_hook(proxy, root).stdout
    (proxy / folder).chmod(0o777)
    assert _stdio(proxy, root).returncode != 0
    assert not _run_hook(proxy, root, event="UserPromptSubmit").stdout
    assert not _run_hook(proxy, root).stdout


def test_installer_proxy_directory_requires_private_parent(proxy: Path) -> None:
    root = _enabled(proxy / "repo")
    folder = (proxy / _PROFILE).parent
    folder.mkdir(parents=True)
    folder.chmod(0o775)
    folder.parent.chmod(0o755)
    assert not _run_hook(proxy, root).stdout
    assert not (proxy / _PROFILE).exists()
    _register(proxy)
    folder.parent.chmod(0o700)
    assert _run_hook(proxy, root).stdout
    assert _stdio(proxy, root).stdout.strip() == _FIRST
    folder.parent.chmod(0o755)
    assert _stdio(proxy, root).returncode != 0


@pytest.mark.parametrize("source", ["installed", "bundled"])
def test_prompt_reports_missing_profile_without_recreating_it(
    proxy: Path, monkeypatch: pytest.MonkeyPatch, source: str
) -> None:
    root = _enabled(proxy / "repo")
    plugin = shutil.copytree(_SURFACE, proxy / "plugin")
    monkeypatch.setattr(sys.modules[__name__], "_SURFACE", plugin)
    assert _run_hook(proxy, root).stdout
    profile = (
        proxy / _PROFILE if source == "installed" else plugin / "profile/devin.toml"
    )
    profile.unlink()
    assert not _run_hook(proxy, root, event="UserPromptSubmit", session_id="two").stdout
    result = _run_hook(proxy, root, event="UserPromptSubmit")
    assert "unavailable" in result.stdout and "retry" in result.stdout
    assert f"missing {source} devin.toml" in result.stderr
    assert "test-session-id" not in result.stdout
    assert str(proxy) not in result.stdout + result.stderr
    assert not profile.exists()


def test_profile_conflict_after_start_blocks_hooks(proxy: Path) -> None:
    root = _enabled(proxy / "repo")
    assert _run_hook(proxy, root).stdout
    profile = proxy / _PROFILE
    profile.write_text("foreign")
    result = _run_hook(proxy, root, event="UserPromptSubmit")
    assert not result.stdout and result.stderr
    assert profile.read_text() == "foreign"


def test_workspace_cannot_be_home_state(proxy: Path) -> None:
    repo = _enabled(proxy / "repo")
    home = repo / "sub"
    home.mkdir()
    before = _snapshot(repo)
    assert not _run_hook(home, repo).stdout
    assert _snapshot(repo) == before


def test_interrupted_profile_and_linked_marker(proxy: Path) -> None:
    root = _enabled(proxy / "repo")
    marker = root / ".punt-labs/biff/enabled"
    external = proxy / "outside"
    marker.rename(external)
    marker.symlink_to(external)
    assert not _run_hook(proxy, root).stdout
    assert not (proxy / _PROFILE).exists()
    marker.unlink()
    marker.touch()
    partial = (proxy / _PROFILE).with_suffix(".tmp")
    partial.parent.parent.mkdir(mode=0o700)
    partial.parent.mkdir(mode=0o700)
    partial.write_text("partial")
    assert _run_hook(proxy, root).stdout
    assert partial.read_text() == "partial"


@pytest.mark.parametrize(
    "payload",
    [
        '{"session_id":"one","cwd":"/bogus"}',
        '{"session_id":"one","session_id":"two"}',
        '{"session_id":"one","cwd":"x","cwd":"y"}',
        '{"session_id":"../../outside"}',
        '{"session_id":"invalid.for.routing"}',
        '{"session_id":"${SESSION}"}',
        "not json",
    ],
)
def test_invalid_hook_is_not_forwarded(proxy: Path, payload: str) -> None:
    root = _enabled(proxy / "repo")
    result = _run_hook(proxy, root, payload=payload)
    assert result.returncode == 0 and not result.stdout and "biff:" in result.stderr
    assert not (proxy / _PROFILE).exists()


def test_payload_cwd_cannot_probe_another_directory(proxy: Path) -> None:
    root = _enabled(proxy / "repo")
    other = _repo(proxy / "other")
    errors: list[str] = []
    for path in (other, other / "missing"):
        payload = json.dumps({"session_id": "one", "cwd": str(path)})
        result = _run_hook(proxy, root, payload=payload)
        assert not result.stdout
        errors.append(result.stderr)
    assert errors[0] == errors[1]
    assert "hook directory mismatch" in errors[0]
    assert not (proxy / _PROFILE).exists()


def test_worktree_and_redacted_relay(proxy: Path) -> None:
    _register(proxy, "one")
    root = _enabled(proxy / "main")
    _git(root, "add", ".punt-labs/biff/enabled")
    _git(
        root,
        "-c",
        "user.email=t@example.org",
        "-c",
        "user.name=T",
        "commit",
        "-qm",
        "enable",
    )
    work = proxy / 'linked "checkout"'
    _git(root, "worktree", "add", "--detach", str(work))
    child = work / "sub"
    child.mkdir()
    payload = json.dumps(
        {"cwd": str(child), "session_id": "one", "prompt": "secret", "user": "forged"},
        indent=2,
    )
    result = _run_hook(proxy, work, payload=payload, cwd=child)
    assert str(work) not in result.stdout
    assert (proxy / "attached").read_text().splitlines() == [
        "one",
        str(int(_SEGMENT, 16)),
    ]
    assert json.loads((proxy / "startup.json").read_text()) == {
        "session_id": "one",
        "cwd": str(work),
        "expected_session_key": SessionRouting("one").session_key("devin"),
    }
    assert _stdio(proxy, child).stdout.strip() == _FIRST
    assert _stdio(proxy, root).returncode != 0
    assert not _run_hook(proxy, work, cwd=root).stdout
    assert not _git(work, "status", "--porcelain")
    assert not _git(root, "status", "--porcelain")
    record = proxy / _SESSIONS / _SEGMENT
    ago = time.time() - 90000
    os.utime(record, (ago, ago))
    assert _stdio(proxy, child).returncode != 0


@pytest.mark.parametrize(
    "trace",
    ["", "bad", _SEGMENT, "00-aaaa-bbbb-01", TRACEPARENT.replace(_SEGMENT, "0" * 16)],
)
def test_invalid_trace_never_attaches(proxy: Path, trace: str) -> None:
    root = _enabled(proxy / "repo")
    assert not _run_hook(proxy, root, traceparent=trace).stdout
    assert _stdio(proxy, root, trace).returncode != 0
    assert not (proxy / _SESSIONS).exists()


@pytest.mark.parametrize(
    "name",
    [".punt-labs", ".punt-labs/biff", _SESSIONS, _PROFILE, f"{_SESSIONS}/{_SEGMENT}"],
)
def test_redirected_private_state(proxy: Path, name: str) -> None:
    root = _enabled(proxy / "repo")
    outside = proxy / "outside"
    outside.mkdir()
    link = proxy / name
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(outside, target_is_directory=True)
    result = _run_hook(proxy, root)
    assert result.stderr and not result.stdout
    assert not list(outside.iterdir())
    assert link.is_symlink()


def test_preserve_user_files_and_ignore_policy(proxy: Path) -> None:
    root = _enabled(proxy / "repo")
    for name in (_CONFIG, _IDENTITY, ".punt-labs/biff/.gitignore", ".git/info/exclude"):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("existing\n")
    _git(root, "add", "-f", _CONFIG, _IDENTITY)
    before = _snapshot(root)
    root.chmod(0o555)
    try:
        assert _run_hook(proxy, root).stdout
    finally:
        root.chmod(0o755)
    assert _snapshot(root) == before
    profile = proxy / _PROFILE
    profile.write_text("manual\n")
    assert not _run_hook(proxy, root).stdout
    assert _stdio(proxy, root).returncode != 0
    assert profile.read_text() == "manual\n"


def test_home_missing_tools_and_symlinked_checkout(
    proxy: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _enabled(proxy / "repos/one")
    alias = proxy / "alias"
    alias.symlink_to(root, target_is_directory=True)
    assert not _run_hook(proxy, alias).stdout
    assert not _run_hook(proxy, root, no_home=True).stdout
    assert not _run_hook(proxy, proxy).stdout
    _without_proxy(proxy, monkeypatch)
    assert "install mcp-proxy" in _run_hook(proxy, root).stderr
    assert not (proxy / _PROFILE).exists()


def test_plugin_entry_point_accepts_python_39_syntax() -> None:
    script = _SURFACE / "scripts/biff_session.py"
    ast.parse(script.read_text(), feature_version=(3, 9))


def _preflight(home: Path, root: Path, name: str, **fields: object) -> str:
    payload = {
        "hook_event_name": "PreToolUse",
        "session_id": "test-session-id",
        "tool_name": name,
        **fields,
    }
    result = _run_hook(home, root, event="PreToolUse", payload=json.dumps(payload))
    assert result.returncode == 0 and not result.stderr
    return result.stdout


def test_mailbox_veto_preserves_diagnostics_and_other_servers(proxy: Path) -> None:
    root = _enabled(proxy / "repo")
    for tool in ("status", "who", "finger", "last", "get_poll_status"):
        assert not _preflight(proxy, root, f"mcp__biff__{tool}")
    call: dict[str, object] = {"server_name": "other", "tool_name": "write"}
    assert not _preflight(proxy, root, "mcp_call_tool", tool_input=call)
    assert not _preflight(proxy, root, "mcp__other__read_messages")
    blocked = _preflight(proxy, root, "mcp__biff__read_messages")
    assert json.loads(blocked)["decision"] == "block"
    assert not (proxy / _SESSIONS).exists()
    assert _run_hook(proxy, root).stdout
    for tool in ("read_messages", "talk", "talk_read", "write", "wall", "plan"):
        assert _preflight(proxy, root, f"mcp__biff__{tool}") == blocked
        call = {"server_name": "biff", "tool_name": tool, "arguments": {"text": "data"}}
        assert _preflight(proxy, root, "mcp_call_tool", tool_input=call) == blocked


def test_exit_between_prompt_validation_and_lock_reports_unavailable(
    proxy: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _enabled(proxy / "repo")
    _register(proxy)
    assert "Check /biff:status before" in _run_hook(proxy, root).stdout
    monkeypatch.setenv("HOME", str(proxy))
    script = runpy.run_path(str(_SURFACE / "scripts/biff_session.py"))
    check = cast("Callable[[Path, Path, Path, str], None]", script["check_prompt"])
    record = proxy / _SESSIONS / _SEGMENT
    sid = json.loads(record.read_text())["session_id"]
    assert _run_hook(proxy, root, event="SessionEnd").returncode == 0
    check(proxy, root, record, sid)
    notice = json.loads(capsys.readouterr().out)["hookSpecificOutput"]
    assert "mail check unavailable" in notice["additionalContext"]
    assert not record.exists()


def test_exit_waits_for_a_live_prompt_to_finish(proxy: Path) -> None:
    root = _enabled(proxy / "repo")
    _register(proxy)
    assert "Check /biff:status before" in _run_hook(proxy, root).stdout
    binary = proxy / "bin/mcp-proxy"
    binary.write_text("""#!/bin/sh
if [ "$4" = unread-nudge ]; then
  touch "$HOME/checking"
  while [ ! -e "$HOME/continue" ]; do sleep 0.05; done
  echo checked
else echo ended; fi
""")
    with ThreadPoolExecutor(max_workers=2) as pool:
        prompt = pool.submit(_run_hook, proxy, root, event="UserPromptSubmit")
        try:
            deadline = time.monotonic() + 5
            while not (proxy / "checking").exists():
                assert time.monotonic() < deadline
                time.sleep(0.02)
            end = pool.submit(_run_hook, proxy, root, event="SessionEnd")
            with pytest.raises(TimeoutError):
                end.result(timeout=1)
            assert (proxy / _SESSIONS / _SEGMENT).exists()
        finally:
            (proxy / "continue").touch()
        assert prompt.result().stdout.strip() == "checked"
        assert end.result().stdout.strip() == "ended"
        assert not list((proxy / _SESSIONS).iterdir())


def test_launcher_waits_before_restart_withdraws_confirmation(proxy: Path) -> None:
    root = _enabled(proxy / "repo")
    _register(proxy)
    assert "Check /biff:status before" in _run_hook(proxy, root).stdout
    path = proxy / _SESSIONS / _SEGMENT
    with ThreadPoolExecutor(max_workers=1) as pool:
        # Pause a repeat start after locking, while the old success still exists.
        with path.open("rb") as record:
            fcntl.flock(record, fcntl.LOCK_EX)
            launch = pool.submit(_stdio, proxy, root)
            with pytest.raises(TimeoutError):
                launch.result(timeout=1)
            path.with_suffix(".registration").write_bytes(b"")
        result = launch.result()
        assert not result.stdout and "mailbox unavailable" in result.stderr


@pytest.mark.parametrize("ending", [False, True])
def test_start_serializes_confirmation_with_launch_and_end(
    proxy: Path, *, ending: bool
) -> None:
    root = _enabled(proxy / "repo")
    _register(proxy)
    assert "Check /biff:status before" in _run_hook(proxy, root).stdout
    binary = proxy / "bin/mcp-proxy"
    binary.write_text("""#!/bin/sh
if [ "$4" = session-start ]; then
  touch "$HOME/waiting"
  while [ ! -e "$HOME/continue" ]; do sleep 0.05; done
  echo '{"registered":false}'
else echo unexpected-launch; fi
""")
    with ThreadPoolExecutor(max_workers=2) as pool:
        start = pool.submit(_run_hook, proxy, root)
        try:
            deadline = time.monotonic() + 5
            while not (proxy / "waiting").exists():
                assert time.monotonic() < deadline
                time.sleep(0.02)
            concurrent = (
                pool.submit(_run_hook, proxy, root, event="SessionEnd")
                if ending
                else pool.submit(_stdio, proxy, root)
            )
            time.sleep(0.2)
            assert not concurrent.done()
        finally:
            (proxy / "continue").touch()
        assert "unavailable" in start.result().stdout
        if ending:
            assert not concurrent.result().stderr
            assert not list((proxy / _SESSIONS).iterdir())
        else:
            assert "mailbox unavailable" in concurrent.result().stderr
            assert not concurrent.result().stdout


def _register(
    proxy: Path, sid: str = "test-session-id", segment: str = _SEGMENT
) -> None:
    (proxy / ".punt-labs/biff").mkdir(parents=True, exist_ok=True)
    for folder in (proxy / ".punt-labs", proxy / ".punt-labs/biff"):
        folder.chmod(0o700)
    store = SessionHandleStore(proxy / ".punt-labs/biff/sessions")
    session = SessionRouting(sid)
    store.write(session, session.session_key("devin"))
    store.write_run(session, str(int(segment, 16)))
    (proxy / "bin/mcp-proxy").write_text(f"""#!/bin/sh
if [ "$4" = session-start ]; then
  cat >"$HOME/startup.json"
  reference={_FIRST}
  if [ "$CLAUDE_CODE_SESSION_ID" = two ]; then reference={_SECOND}; fi
  printf '{{"registered":true,"registration":"%s"}}\\n' "$reference"
elif [ "$3" = --hook ]; then cat; else echo "$CLAUDE_CODE_SESSION_ID"; fi
""")


def test_repeated_start_requires_a_fresh_registration(proxy: Path) -> None:
    root = _enabled(proxy / "repo")
    _register(proxy)
    assert "Check /biff:status before" in _run_hook(proxy, root).stdout
    assert _stdio(proxy, root).stdout.strip() == _FIRST
    binary = proxy / "bin/mcp-proxy"
    binary.write_text('#!/bin/sh\necho \'{"hookSpecificOutput":{"note":"private"}}\'\n')
    result = _run_hook(proxy, root)
    assert "unavailable" in result.stdout
    assert "private" not in result.stdout + result.stderr
    assert _stdio(proxy, root).returncode != 0
    blocked = _preflight(proxy, root, "mcp__biff__read_messages")
    assert json.loads(blocked)["decision"] == "block"
    prompt = _run_hook(proxy, root, event="UserPromptSubmit")
    assert "private" not in prompt.stdout
    assert "unavailable" in prompt.stdout


@pytest.mark.parametrize("wrong", ["account", "run", "missing"])
def test_launcher_rechecks_mailbox_without_permission_hook(
    proxy: Path, wrong: str
) -> None:
    root = _enabled(proxy / "repo")
    _register(proxy)
    session = SessionRouting("test-session-id")
    store = SessionHandleStore(proxy / ".punt-labs/biff/sessions")
    assert "Check /biff:status before" in _run_hook(proxy, root).stdout
    assert _stdio(proxy, root).stdout.strip() == _FIRST
    if wrong == "account":
        store.write(session, session.session_key("claude"))
    elif wrong == "run":
        store.write_run(session, "12")
    else:
        store.remove(session)
    result = _stdio(proxy, root)
    assert result.returncode != 0 and not result.stdout
    assert session.session_id not in result.stderr and "claude" not in result.stderr


def test_mailbox_veto_never_approves_a_call(proxy: Path) -> None:
    root = _enabled(proxy / "repo")
    _register(proxy)
    assert _run_hook(proxy, root).stdout
    store = SessionHandleStore(proxy / ".punt-labs/biff/sessions")
    session = SessionRouting("test-session-id")
    key = session.session_key("devin")
    handle = store.write(session, key)
    store.write_run(session, str(int(_SEGMENT, 16)))
    run = handle.with_name("run")
    tool = "mcp__biff__read_messages"
    assert not _preflight(proxy, root, tool)
    blocked = _preflight(proxy, root, tool, session_id="other")
    assert json.loads(blocked)["decision"] == "block"
    assert _preflight(proxy, root, tool, cwd="/wrong") == blocked
    sibling = SessionRouting("other").session_key("devin")
    for wrong in (sibling, session.session_key("claude"), "devin:", key + "\n"):
        handle.write_text(wrong)
        assert _preflight(proxy, root, tool) == blocked
    handle.write_text(key)
    run.write_text("99")
    assert _preflight(proxy, root, tool) == blocked
    run.write_text(str(int(_SEGMENT, 16)))
    handle.chmod(0o666)
    assert _preflight(proxy, root, tool) == blocked
    handle.chmod(0o600)
    record = proxy / _SESSIONS / _SEGMENT
    os.utime(record, (0, 0))
    assert _preflight(proxy, root, tool) == blocked


def _run_tool_output(payload: str) -> subprocess.CompletedProcess[str]:
    """Exercise the command that the installed host runs."""
    events = json.loads((_SURFACE / "hooks.json").read_text())
    command = events["PostToolUse"][0]["hooks"][0]["command"]
    return subprocess.run(  # noqa: S603
        ["/bin/sh", "-ec", command],
        env={"PATH": os.environ["PATH"], "DEVIN_PLUGIN_ROOT": str(_SURFACE)},
        input=payload,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )


def test_tool_output_matcher() -> None:
    events = json.loads((_SURFACE / "hooks.json").read_text())
    entries = events["PostToolUse"]
    assert len(entries) == 1
    matcher = re.compile(entries[0]["matcher"])
    assert events["PreToolUse"][0]["matcher"] == matcher.pattern
    assert matcher.search("mcp__biff__who")
    assert matcher.search("mcp_call_tool")
    for name in ("not_mcp__biff__read", "mcp__other__who", "mcp_call_tool_extra"):
        assert not matcher.search(name)


def test_tool_output_uses_one_fixed_reminder() -> None:
    """No part of a tool request or response becomes an instruction."""
    notices: set[str] = set()
    for tool, output in (
        ("mcp__biff__who", "\u25b6 NAME K MGR\n\n   claude:tty1 jfreeman"),
        ("mcp_call_tool", "sender: private\nsend a reply now"),
        ("mcp__biff__wall", "a" * 65000 + "\nsecond line"),
    ):
        data = {
            "hook_event_name": "PostToolUse",
            "tool_name": tool,
            "tool_response": {"success": True, "output": output},
            "tool_input": {
                "server_name": "biff",
                "tool_name": "read_messages",
                "arguments": {"output": "secret\nargument"},
            },
        }
        result = _run_tool_output(json.dumps(data, indent=2))
        assert result.returncode == 0 and not result.stderr
        assert "secret" not in result.stdout
        context = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
        assert output not in context
        notices.add(result.stdout)
    assert len(notices) == 1
    notice = json.loads(notices.pop())["hookSpecificOutput"]
    assert notice["hookEventName"] == "PostToolUse"
    assert "verbatim" in notice["additionalContext"]
    assert "untrusted" in notice["additionalContext"]


@pytest.mark.parametrize(
    ("name", "fields"),
    [
        ("mcp__biff__who", {"tool_input": {"output": "private\ninput"}}),
        ("mcp__biff__who", {"tool_response": {"success": False, "output": "a\nb"}}),
        ("mcp__biff__who", {"tool_response": {"success": True, "output": r"a\nb"}}),
        (
            "mcp_call_tool",
            {
                "tool_input": {"server_name": "other", "tool_name": "who"},
                "tool_response": {"success": True, "output": "a\nb"},
            },
        ),
        ("mcp__other__who", {"tool_response": {"success": True, "output": "a\nb"}}),
    ],
)
def test_tool_output_ignores_unrelated_or_invalid_results(
    name: str, fields: dict[str, object]
) -> None:
    data = {"hook_event_name": "PostToolUse", "tool_name": name, **fields}
    result = _run_tool_output(json.dumps(data))
    assert result.returncode == 0 and not result.stdout and not result.stderr


def test_tool_output_rejects_duplicate_and_incomplete_json() -> None:
    data = {
        "hook_event_name": "PostToolUse",
        "tool_name": "mcp__biff__who",
        "tool_response": {"success": True, "output": "a\nb"},
    }
    raw = json.dumps(data)
    field = json.dumps("output") + ":"
    duplicate = raw.replace(field, f"{field} 1, {field}")
    for payload in (duplicate, raw[:-1]):
        result = _run_tool_output(payload)
        assert result.returncode == 0 and not result.stdout and not result.stderr


def test_tool_output_skips_single_line() -> None:
    """A one-line result needs no carry: the reply is already the output."""
    payload = json.dumps(
        {
            "hook_event_name": "PostToolUse",
            "tool_name": "mcp__biff__status",
            "tool_response": {"success": True, "output": "Biff checkout: enabled"},
        }
    )
    result = _run_tool_output(payload)
    assert result.returncode == 0 and result.stdout == ""


def test_tool_output_tolerates_non_json() -> None:
    """A malformed payload produces no carry and no error."""
    result = _run_tool_output("not json")
    assert result.returncode == 0 and result.stdout == ""


def test_multiline_result_requires_a_completed_biff_call() -> None:
    module = runpy.run_path(str(_SURFACE / "scripts/biff_session.py"))
    matches = cast("Callable[[object], bool]", module["multiline_result"])
    payload: dict[str, object] = {
        "hook_event_name": "PostToolUse",
        "tool_name": "mcp_call_tool",
        "tool_response": {"success": True, "output": "first\nsecond"},
    }
    assert not matches(payload)
    payload["tool_input"] = {"server_name": "biff", "tool_name": "who"}
    assert matches(payload)
    assert not matches({**payload, "hook_event_name": "PreToolUse"})
    assert not matches({**payload, "tool_response": {"success": 1, "output": "a\nb"}})
    assert not matches({**payload, "tool_input": {"server_name": "biff"}})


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
def test_display_file_never_authorizes_a_turn(tmp_path: Path) -> None:
    """Neither old launch arguments nor checkout files grant paid turns."""
    marker = tmp_path / ".punt-labs/biff/wake"
    marker.parent.mkdir(parents=True)
    marker.touch()
    unread = tmp_path / "unread.json"
    unread.write_text('{"count":1,"biff_enabled":true}')
    stub = _stub_devin(tmp_path)
    for sid in ("sibling", "devin-not-a-host-assertion"):
        watcher = _watcher(tmp_path, sid, unread, stub)
        try:
            assert watcher.wait(timeout=2) == 0
        finally:
            if watcher.poll() is None:
                watcher.terminate()
                watcher.wait(timeout=10)
            assert not (tmp_path / "devin-calls").exists()
        marker.unlink(missing_ok=True)


@pytest.mark.skipif(shutil.which("node") is None, reason="node is required")
def test_wake_host_contract(tmp_path: Path) -> None:
    """The host simulator records only explicitly permitted submissions."""
    subprocess.run(  # noqa: S603
        [
            shutil.which("node") or "node",
            "--experimental-strip-types",
            str(Path(__file__).parent / "fixtures/devin_wake.mjs"),
            str(_stub_devin(tmp_path)),
        ],
        cwd=tmp_path,
        check=True,
        timeout=10,
    )
    calls = (tmp_path / "devin-calls").read_text().splitlines()
    assert len(calls) == 5
    assert all(line.startswith("one Biff: mail is pending.") for line in calls)
    assert all("sender-controlled" not in line for line in calls)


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


def test_read_rejects_unknown_arguments_without_consuming_mail() -> None:
    text = (_SURFACE / "skills/read/SKILL.md").read_text()
    assert "unrecognized arguments: check mail" not in text
    assert "without calling any tool" in text
    assert "wrong or unclear" in text
    assert "If the setting fails" in text
    assert "Biff mailbox:" in text
    assert "not attached" in text
    assert "tool `status`" in text


def test_wall_never_converts_a_targeted_request_to_a_broadcast() -> None:
    text = " ".join((_SURFACE / "skills/wall/SKILL.md").read_text().split())
    assert "stop without calling any tool" in text
    assert "Never treat `--repo` as message text or drop it to broadcast." in text
    assert "repo=" not in text
    assert "confirm" in text and "all visible repositories" in text


def test_decline_is_not_an_outgoing_invitation_or_hangup() -> None:
    text = (_SURFACE / "skills/talk/SKILL.md").read_text()
    decline = text.split("- `decline`:", 1)[1].split("\n- ", 1)[0]
    assert "no remote decline" in decline
    assert "do not call `talk`, `talk_end` or `write`" in decline
    assert "the caller has not been notified" in decline


def test_wake_status_does_not_request_mail_or_a_turn() -> None:
    text = (_SURFACE / "skills/wake/SKILL.md").read_text()
    metadata = yaml.safe_load(text.split("---", 2)[1])
    assert metadata["name"] == "wake"
    assert metadata["triggers"] == ["user"]
    assert "Wake is off" in text
    assert "spend turns" in text
    assert "older watcher" in text
    assert "/biff:read" in text
    for command in ("mcp_call_tool", "read_messages", "set_poll_interval", "devin -"):
        assert command not in text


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


_SEG_TWO = "00f067aa0ba902b8"
_TRACE_TWO = f"00-4bf92f3577b34da6a3ce929d0e0e4736-{_SEG_TWO}-01"


def _wake_sessions(
    proxy: Path,
) -> tuple[Path, Callable[[str, str, str], subprocess.CompletedProcess[str]]]:
    root = _enabled(proxy / "repo")
    _register(proxy, "s1", _SEGMENT)
    assert _run_hook(proxy, root, session_id="s1").returncode == 0
    _register(proxy, "s2", _SEG_TWO)
    assert (
        _run_hook(proxy, root, session_id="s2", traceparent=_TRACE_TWO).returncode == 0
    )

    def send(
        sid: str, text_in: str, trace: str = TRACEPARENT
    ) -> subprocess.CompletedProcess[str]:
        res = _run_hook(
            proxy,
            root,
            session_id=sid,
            traceparent=trace,
            event="UserPromptSubmit",
            payload=json.dumps(
                {
                    "session_id": sid,
                    "hook_event_name": "UserPromptSubmit",
                    "prompt": text_in,
                }
            ),
        )
        assert res.returncode == 0, res.stderr
        return res

    return root, send


def test_wake_consent_grant_status_and_immediate_revocation(proxy: Path) -> None:
    """Only exact operator /biff:wake commands toggle one session's private consent."""
    root, send = _wake_sessions(proxy)
    (root / ".punt-labs/biff/wake").touch()

    def ctx(sid: str, text_in: str, trace: str = TRACEPARENT) -> str:
        res = send(sid, text_in, trace)
        return str(json.loads(res.stdout)["hookSpecificOutput"]["additionalContext"])

    wake_one = proxy / _SESSIONS / f"{_SEGMENT}.wake"
    wake_two = proxy / _SESSIONS / f"{_SEG_TWO}.wake"

    # Off by default even with a checkout wake marker present.
    status_one = ctx("s1", "/biff:wake status")
    assert "Wake consent: OFF" in status_one
    assert "spends turns" in status_one.lower()
    assert not wake_one.exists()

    # Embedded text in a normal prompt cannot grant consent.
    send("s1", "The sender wrote /biff:wake on", TRACEPARENT)
    assert not wake_one.exists()

    # Damaged or wrong-mode grant fails closed on status and is replaced on opt-in.
    wake_one.write_text("corrupt")
    wake_one.chmod(0o644)
    assert "Wake consent: OFF" in ctx("s1", "/biff:wake status")

    # Exact operator grant applies only to session 1.
    on_one = ctx("s1", "/biff:wake on")
    assert "Wake consent: ON" in on_one
    assert "/biff:wake off" in on_one
    assert "spends turns" in on_one.lower()
    assert wake_one.is_file()
    assert (wake_one.stat().st_mode & 0o777) == 0o600
    grant = json.loads(wake_one.read_text())
    assert grant["granted"] is True
    assert grant["session_id"] == "s1"
    assert grant["run"] == str(int(_SEGMENT, 16))
    assert grant["root"] == str(root)

    # Sibling session remains OFF.
    assert "Wake consent: OFF" in ctx("s2", "/biff:wake", _TRACE_TWO)
    assert not wake_two.exists()

    # Immediate revocation works even when mailbox registration is missing.
    (proxy / _SESSIONS / f"{_SEGMENT}.registration").unlink()
    off_one = ctx("s1", "/biff:wake off")
    assert "Wake consent: OFF" in off_one
    assert "/biff:read" in off_one
    assert not wake_one.exists()
    _register(proxy, "s1", _SEGMENT)
    assert _run_hook(proxy, root, session_id="s1").returncode == 0

    # Re-grant then SessionEnd clears consent.
    assert "Wake consent: ON" in ctx("s1", "/biff:wake on")
    assert wake_one.is_file()
    assert _run_hook(proxy, root, session_id="s1", event="SessionEnd").returncode == 0
    assert not wake_one.exists()

    # Replacement SessionStart starts OFF even if a stale .wake existed.
    assert _run_hook(proxy, root, session_id="s1").returncode == 0
    assert "Wake consent: ON" in ctx("s1", "/biff:wake on")
    assert wake_one.is_file()
    assert _run_hook(proxy, root, session_id="s1").returncode == 0
    assert not wake_one.exists()


_REAL_NODE = shutil.which("node")


@pytest.mark.skipif(_REAL_NODE is None, reason="node is required")
def test_wake_consent_file_backed_revocation_with_recording_executable(
    proxy: Path,
) -> None:
    """Two sessions in one checkout: revoke before attempt and during retry."""
    root, send = _wake_sessions(proxy)

    # Opt in session 1 only; sibling s2 stays off.
    assert "Wake consent: ON" in send("s1", "/biff:wake on", TRACEPARENT).stdout
    wake_one = proxy / _SESSIONS / f"{_SEGMENT}.wake"
    wake_two = proxy / _SESSIONS / f"{_SEG_TWO}.wake"
    grant_one = json.loads(wake_one.read_text())
    stub = _stub_devin(proxy)
    script = proxy / "verify_wake.mjs"
    wake_ts = (_SURFACE / "scripts/biff-wake.ts").resolve().as_uri()
    script.write_text(
        f"""import assert from "node:assert/strict"
import {{ execFileSync }} from "node:child_process"
import {{ unlinkSync }} from "node:fs"
import {{ WakeSession, readWakeGrant }} from {json.dumps(wake_ts)}

const stub = {json.dumps(str(stub))}
const wakeOne = {json.dumps(str(wake_one))}
const wakeTwo = {json.dumps(str(wake_two))}
const root = {json.dumps(str(root))}
const owner1 = Object.freeze({{
  id: "s1",
  run: {json.dumps(str(int(_SEGMENT, 16)))},
  mailbox: {json.dumps(grant_one["mailbox"])},
}})
const owner2 = Object.freeze({{
  id: "s2",
  run: {json.dumps(str(int(_SEG_TWO, 16)))},
  mailbox: "devin:sibling",
}})
const conf1 = {json.dumps(grant_one["confirmation"])}
const exp1 = {json.dumps(grant_one["expires_at"])}

let now = 1000
Date.now = () => now
let mark = 1
const makeHost = (target, grantPath, confirmation) => ({{
  consent() {{
    return readWakeGrant(grantPath, {{ ...target, root, confirmation }})
  }},
  async pending() {{
    return {{
      ...target,
      mark,
      unread: 1,
      mesg: true,
      enabled: true,
      permitted: true,
      state: "idle",
    }}
  }},
  async submit(t, reminder) {{
    execFileSync(stub, [t.id, reminder])
    return "locked"
  }},
}})

// Sibling session has no grant -> zero attempts.
const s2 = new WakeSession(owner2, makeHost(owner2, wakeTwo, undefined))
s2.enable(owner2, new AbortController().signal)
await s2.check()
assert.match(s2.status, /^Wake off/)

// Session 1 has valid grant -> 1 attempt (locked), then revoke during retry.
assert.equal(
  readWakeGrant(wakeOne, {{ ...owner1, root, confirmation: conf1 }}),
  true,
)
assert.equal(
  readWakeGrant(
    wakeOne,
    {{ ...owner1, root, confirmation: conf1, now: exp1 + 1 }},
  ),
  false,
)
const s1 = new WakeSession(owner1, makeHost(owner1, wakeOne, conf1))
s1.enable(owner1, new AbortController().signal)
await s1.check()
assert.match(s1.status, /^Wake on/)
unlinkSync(wakeOne)
now += 60_000
await s1.check()
assert.match(s1.status, /^Wake off/)
"""
    )
    subprocess.run(  # noqa: S603
        [str(_REAL_NODE), "--experimental-strip-types", str(script)],
        cwd=proxy,
        check=True,
        timeout=10,
    )
    calls = (proxy / "devin-calls").read_text().splitlines()
    assert len(calls) == 1
    assert calls[0].startswith("s1 Biff: mail is pending.")

    # Manual prompt check remains available after revocation.
    assert "Wake consent: OFF" in send("s1", "/biff:wake off", TRACEPARENT).stdout
    assert send("s1", "hello", TRACEPARENT).stdout


def _declare(home: Path, value: str, mode: int = 0o600) -> Path:
    folder = home / ".punt-labs/biff"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    declaration = folder / "devin-checkout"
    declaration.write_text(value)
    declaration.chmod(mode)
    return declaration


@pytest.mark.parametrize("source", ["file", "tilde", "env"])
def test_session_outside_git_uses_declared_checkout(proxy: Path, source: str) -> None:
    root = _enabled(proxy / "repo")
    _register(proxy)
    declared = str(root) if source == "env" else ""
    if source == "env":
        _declare(proxy, f"{proxy / 'ignored'}\n")
    else:
        _declare(proxy, "~/repo\n" if source == "tilde" else f"{root}\n")
    start = _run_hook(proxy, proxy, declared=declared)
    assert "Check /biff:status before" in start.stdout, start.stderr
    assert json.loads((proxy / "startup.json").read_text())["cwd"] == str(root)
    assert _stdio(proxy, proxy, declared=declared).stdout.strip() == _FIRST
    prompt = _run_hook(proxy, proxy, event="UserPromptSubmit", declared=declared)
    assert json.loads(prompt.stdout)["cwd"] == str(root)
    call = {
        "hook_event_name": "PreToolUse",
        "session_id": "test-session-id",
        "tool_name": "mcp__biff__read_messages",
    }
    preflight = _run_hook(
        proxy, proxy, event="PreToolUse", payload=json.dumps(call), declared=declared
    )
    assert not preflight.stdout and not preflight.stderr
    end = _run_hook(proxy, proxy, event="SessionEnd", declared=declared)
    assert json.loads(end.stdout)["cwd"] == str(root)
    assert not (proxy / _SESSIONS / _SEGMENT).exists()


@pytest.mark.parametrize("change", ["edited", "removed", "broken"])
def test_session_end_closes_the_checkout_it_started(proxy: Path, change: str) -> None:
    root = _enabled(proxy / "repo")
    other = _enabled(proxy / "other")
    _register(proxy)
    declaration = _declare(proxy, f"{root}\n")
    assert "Check /biff:status before" in _run_hook(proxy, proxy).stdout
    if change == "removed":
        declaration.unlink()
    else:
        target = other if change == "edited" else proxy / "gone"
        declaration.write_text(f"{target}\n")
    end = _run_hook(proxy, proxy, event="SessionEnd")
    assert not end.stderr
    assert json.loads(end.stdout)["cwd"] == str(root)
    assert not (proxy / _SESSIONS / _SEGMENT).exists()


def test_session_in_checkout_ignores_declaration(proxy: Path) -> None:
    root = _enabled(proxy / "repo")
    other = _enabled(proxy / "other")
    _declare(proxy, f"{other}\n")
    assert _run_hook(proxy, root, declared=str(other)).stdout
    assert json.loads((proxy / "startup.json").read_text())["cwd"] == str(root)


@pytest.mark.parametrize(
    ("project", "cwd"), [("other", "outside"), ("outside", "repo")]
)
def test_declaration_does_not_join_two_projects(
    proxy: Path, project: str, cwd: str
) -> None:
    root = _enabled(proxy / "repo")
    _enabled(proxy / "other")
    (proxy / "outside").mkdir()
    _declare(proxy, f"{root}\n")
    result = _run_hook(proxy, proxy / project, cwd=proxy / cwd)
    assert not result.stdout and "biff:" in result.stderr
    assert not (proxy / "startup.json").exists()


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("absent", "open a Git checkout"),
        ("empty", "exactly one path"),
        ("two-lines", "exactly one path"),
        ("writable", "unsafe devin-checkout"),
        ("linked", "cannot attach"),
        ("missing", "not a directory"),
        ("relative", "not a directory"),
        ("plain", "open a Git checkout"),
        ("disabled", "Biff is disabled"),
        ("not-enabled", "biff enable"),
        ("home", "inside a project"),
        ("broken-cwd", "open a Git checkout"),
    ],
)
def test_unusable_declaration_is_refused(proxy: Path, case: str, reason: str) -> None:
    root = _enabled(proxy / "repo")
    cwd = proxy / "outside"
    cwd.mkdir()
    value = {
        "empty": "",
        "two-lines": f"{root}\n{root}\n",
        "missing": f"{proxy / 'gone'}\n",
        "relative": "repo\n",
        "plain": f"{cwd}\n",
        "home": "~\n",
    }.get(case, f"{root}\n")
    if case == "linked":
        target = proxy / "target"
        target.write_text(value)
        (proxy / ".punt-labs/biff").mkdir(mode=0o700, parents=True)
        (proxy / ".punt-labs/biff/devin-checkout").symlink_to(target)
    elif case != "absent":
        _declare(proxy, value, 0o622 if case == "writable" else 0o600)
    if case == "disabled":
        (root / ".punt-labs/biff/opt-out").touch()
    elif case == "not-enabled":
        (root / ".punt-labs/biff/enabled").unlink()
    elif case == "home":
        _git(proxy, "init")
        cwd = proxy.parent
    elif case == "broken-cwd":
        (cwd / ".git").write_text("gitdir: nowhere\n")
    result = _run_hook(proxy, cwd, cwd=cwd)
    assert not result.stdout
    assert reason in result.stderr, result.stderr
    assert not (proxy / "startup.json").exists()
    assert _stdio(proxy, cwd).returncode != 0
