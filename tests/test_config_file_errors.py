"""A config file biff cannot use fails the call that read it, never the process."""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError

from biff import doctor
from biff.caller_identity import CallerIdentity
from biff.checkout import Checkout
from biff.config import load_yaml_config, load_yaml_local
from biff.doctor import Diagnostics
from biff.ethos_team import EthosTeams
from biff.models import BiffConfig
from biff.plugins.claude_code import hook
from biff.plugins.claude_code.session_lifecycle import SessionLifecycle
from biff.plugins.contract import CheckResult, PluginRegistry
from biff.relay_check import LocalRelayCheck
from biff.server.caller_middleware import CallerIdentityMiddleware
from biff.server.caller_policy import CallerPolicy
from biff.server.daemon_calls import BiffdRefusedError
from tests._daemon_rig import DaemonRig, config, rig
from tests.test_enablement import _make_repo

__all__ = ["config", "rig"]


@pytest.fixture
def biff_dir(tmp_path: Path) -> Iterator[Path]:
    """Return ``.punt-labs/biff`` for a temp repo, readable again after the test."""
    if os.geteuid() == 0:
        pytest.skip("root reads any file")
    directory = _make_repo(tmp_path) / ".punt-labs" / "biff"
    directory.mkdir(parents=True)
    yield directory
    directory.chmod(0o700)
    for child in directory.iterdir():
        child.chmod(0o600)


# -- the server survives a bad config file ------------------------------------


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("set_poll_interval", {"interval": "5m"}),
        ("biff_relay", {"relay_type": "local"}),
    ],
)
async def test_a_malformed_local_config_fails_the_tool_and_not_the_server(
    rig: DaemonRig,
    biff_dir: Path,
    tool: str,
    args: dict[str, object],
) -> None:
    (biff_dir / "config.local.yaml").write_text("key: [unclosed\n")
    kai = await rig.client(
        "kai",
        config=BiffConfig(user="kai", repo_name="test"),
        repo_root=biff_dir.parents[1],
    )

    with pytest.raises(ToolError, match=r"config\.local\.yaml"):
        await kai.client.call_tool(tool, args)

    assert not (await kai.client.call_tool("who")).is_error


async def test_an_unreadable_local_config_fails_the_tool_and_not_the_server(
    rig: DaemonRig, biff_dir: Path
) -> None:
    local = biff_dir / "config.local.yaml"
    local.write_text("poll_interval: 30\n")
    local.chmod(0)
    kai = await rig.client(
        "kai",
        config=BiffConfig(user="kai", repo_name="test"),
        repo_root=biff_dir.parents[1],
    )

    with pytest.raises(ToolError, match=r"config\.local\.yaml"):
        await kai.client.call_tool("set_poll_interval", {"interval": "5m"})

    assert not (await kai.client.call_tool("who")).is_error


# -- a file that is not a mapping ---------------------------------------------


@pytest.mark.parametrize("text", ["- a\n- b\n", "just a string\n", "42\n"])
def test_a_config_that_is_not_a_mapping_is_named(biff_dir: Path, text: str) -> None:
    (biff_dir / "config.yaml").write_text(text)

    with pytest.raises(ToolError, match=r"config\.yaml.*mapping"):
        load_yaml_config(biff_dir.parents[1])


@pytest.mark.parametrize("text", ["", "# only a comment\n"])
def test_an_empty_config_stays_zero_config(biff_dir: Path, text: str) -> None:
    (biff_dir / "config.local.yaml").write_text(text)

    assert load_yaml_local(biff_dir.parents[1]) == {}


# -- ethos team files ---------------------------------------------------------


def test_an_unreadable_team_file_is_logged_with_its_path(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    if os.geteuid() == 0:
        pytest.skip("root reads any file")
    teams = tmp_path / ".punt-labs" / "ethos" / "teams"
    teams.mkdir(parents=True)
    team = teams / "t.yaml"
    team.write_text("name: t\n")
    team.chmod(0)
    try:
        with caplog.at_level(logging.WARNING, logger="biff.ethos_team"):
            EthosTeams.from_repo(tmp_path, "o/r")
    finally:
        team.chmod(0o600)

    assert (str(team) in caplog.text, "Permission denied" in caplog.text) == (
        True,
        True,
    )


# -- doctor -------------------------------------------------------------------


def test_doctor_prints_every_check_when_the_config_directory_is_unreadable(
    biff_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    biff_dir.chmod(0)
    ok = CheckResult("stub", True, "ok", required=False)
    with (
        patch.object(doctor, "find_git_root", return_value=biff_dir.parents[1]),
        patch.object(doctor, "_check_gh_cli", return_value=ok),
        patch.object(doctor, "_check_plugin_installed", return_value=ok),
        patch.object(doctor, "_check_user_commands", return_value=ok),
    ):
        code = Diagnostics(PluginRegistry()).run()

    out = capsys.readouterr().out
    assert code == 1
    for name in ("Relay", "Config", "Enabled", "Git hooks", "CI workflow"):
        assert f" {name}: " in out
    assert str(biff_dir) in out
    assert "before starting biff" not in out


@pytest.mark.parametrize("name", ["config.yaml", "config.local.yaml"])
def test_the_config_check_fails_for_an_unreadable_file(
    biff_dir: Path, name: str
) -> None:
    (biff_dir / name).write_text("poll_interval: 30\n")
    (biff_dir / name).chmod(0)

    result = LocalRelayCheck.config_file(biff_dir.parents[1])

    assert (result.passed, name in result.message) == (False, True)


def test_the_ci_warning_does_not_abort_on_an_unreadable_config(
    biff_dir: Path,
) -> None:
    (biff_dir / "config.yaml").write_text("poll_interval: 30\n")
    (biff_dir / "config.yaml").chmod(0)

    warning = LocalRelayCheck.notify_warning(biff_dir.parents[1])

    assert warning is not None
    assert "config.yaml" in warning


@pytest.mark.parametrize("relay", ["5", "nats", "[a]"])
def test_the_ci_warning_does_not_abort_on_a_relay_of_the_wrong_shape(
    biff_dir: Path, relay: str
) -> None:
    (biff_dir / "config.yaml").write_text(f"relay: {relay}\n")
    workflows = biff_dir.parents[1] / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "biff-notify.yml").write_text("on: push\n")

    warning = LocalRelayCheck.notify_warning(biff_dir.parents[1])

    assert warning is not None
    assert "'relay' must be a mapping" in warning


# -- session lifecycle --------------------------------------------------------


def test_the_transport_note_logs_the_file_it_could_not_read(
    biff_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (biff_dir / "config.yaml").write_text("relay: [unclosed\n")

    with caplog.at_level(logging.WARNING):
        note = SessionLifecycle({"cwd": str(biff_dir.parents[1])}).checkout_note()

    assert note == ""
    assert str(biff_dir / "config.yaml") in caplog.text


# -- the caller middleware ----------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Refusing:
    """A binder that reads the markers, as the real one does, then is refused."""

    checkout: Checkout
    # What happens while the bind waits its turn, before it reads the markers.
    waiting: Callable[[], None] = lambda: None

    def __call__(self, caller: CallerIdentity) -> _Refusing:
        del caller
        return self

    async def __aenter__(self) -> None:
        self.waiting()
        with self.checkout.pinned():
            msg = "biffd refused"
            raise BiffdRefusedError(msg)

    async def __aexit__(self, *exc: object) -> None:
        del exc


async def test_a_refused_settings_call_still_reads_the_markers_once(
    tmp_path: Path,
) -> None:
    reads: list[bool] = []

    def markers() -> bool:
        reads.append(True)
        return True

    checkout = Checkout.following(tmp_path, markers)
    mcp = FastMCP("t")

    @mcp.tool
    def biff_relay() -> str:
        _ = checkout.off
        _ = checkout.off
        return "ok"

    mcp.add_middleware(
        CallerIdentityMiddleware(CallerPolicy(_Refusing(checkout)), checkout.reserved)
    )
    async with Client(mcp) as client:
        await client.call_tool(
            "biff_relay", {"_caller": {"session_id": "s", "agent_id": "a"}}
        )

    assert len(reads) == 1


async def test_a_call_reads_the_markers_after_it_has_waited_its_turn(
    tmp_path: Path,
) -> None:
    enabled = [True]
    checkout = Checkout.following(tmp_path, lambda: enabled[0])
    seen: list[bool] = []
    mcp = FastMCP("t")

    @mcp.tool
    async def biff_relay() -> str:
        seen.append(checkout.off)
        return "ok"

    def disabled_meanwhile() -> None:
        enabled[0] = False

    binder = _Refusing(checkout, disabled_meanwhile)
    mcp.add_middleware(
        CallerIdentityMiddleware(CallerPolicy(binder), checkout.reserved)
    )
    async with Client(mcp) as client:
        await client.call_tool(
            "biff_relay", {"_caller": {"session_id": "s", "agent_id": "a"}}
        )

    assert seen == [True]


# -- the SessionStart hook ----------------------------------------------------


@pytest.mark.parametrize("command", ["cc_session_start", "cc_session_resume"])
def test_session_start_tells_the_session_which_marker_it_cannot_read(
    biff_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: str,
) -> None:
    repo = biff_dir.parents[1]
    monkeypatch.chdir(repo)
    monkeypatch.setattr(hook, "_read_hook_input", dict)
    biff_dir.chmod(0)

    getattr(hook, command)()

    output = json.loads(capsys.readouterr().out)
    context = output["hookSpecificOutput"]["additionalContext"]
    assert str(biff_dir) in context


@pytest.mark.parametrize("payload", [{}, {"cwd": "/nonexistent"}])
@pytest.mark.parametrize("command", ["cc_session_start", "cc_session_resume"])
def test_session_start_in_a_deleted_directory_says_nothing_and_logs_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    command: str,
    payload: dict[str, object],
) -> None:
    gone = tmp_path / "gone"
    gone.mkdir()
    monkeypatch.chdir(gone)
    gone.rmdir()
    monkeypatch.setattr(hook, "_read_hook_input", lambda: dict(payload))

    with caplog.at_level(logging.WARNING):
        getattr(hook, command)()

    assert capsys.readouterr().out == ""
    assert "cannot find its checkout" in caplog.text
