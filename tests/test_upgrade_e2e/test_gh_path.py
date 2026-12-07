"""biff as Claude Code uses it, with biffd started by its service file."""

from __future__ import annotations

import uuid

import pytest

from tests.test_upgrade_e2e.rig import ToolAnswer, UpgradeRig

pytestmark = pytest.mark.subprocess

_REFUSALS = ("already belongs to", "session_conflict", "another relay")
_CALLS: list[tuple[str, dict[str, object]]] = [
    ("who", {}),
    ("write", {"to": "bob", "message": "upgrade gate"}),
    ("read_messages", {}),
]


async def _open_and_call(rig: UpgradeRig, user: str) -> tuple[list[ToolAnswer], str]:
    """Open a session the way Claude Code does, call the tools; return a report.

    biffd must hold the session, as *user*, before the first tool call.
    """
    session_id = str(uuid.uuid4())
    scripts = await rig.start_session(session_id, rig.repo)
    # Check the shipped scripts' registration before any direct hook call, which
    # could register the session even when the scripts silently failed.
    held = await rig.who()
    assert rig.users_in(held) == {user}, (
        f"hook scripts: {scripts}\nwho before the direct hook: {held!r}\n{rig.logs()}"
    )
    hook = await rig.start_session_directly(session_id, rig.repo)
    answers = await rig.call_tools(session_id, rig.repo, _CALLS)
    report = (
        f"hook scripts: {scripts}\ndirect hook: {hook}\n"
        f"who before the tools: {held!r}\nanswers: {answers}\n{rig.logs()}"
    )
    assert hook.returncode == 0, report
    return answers, report


def _assert_answered(rig: UpgradeRig, answers: list[ToolAnswer], report: str) -> None:
    assert [a.tool for a in answers if a.is_error or not a.text.strip()] == [], report
    log = rig.logs().lower()
    assert [r for r in _REFUSALS if r in log] == [], report


async def test_session_user_is_the_github_login_biffd_finds(
    rig_with_gh: UpgradeRig,
) -> None:
    """With ``gh`` on biffd's PATH, hook and MCP agree on the GitHub login."""
    rig = rig_with_gh
    answers, report = await _open_and_call(rig, rig.GH_LOGIN)
    _assert_answered(rig, answers, report)
    assert rig.users_in(answers[0].text) == {rig.GH_LOGIN}, report


async def test_session_user_is_the_os_login_without_gh_on_biffd_path(
    rig_without_gh: UpgradeRig,
) -> None:
    """With no ``gh`` on biffd's PATH, hook and MCP still agree, on the login name."""
    rig = rig_without_gh
    answers, report = await _open_and_call(rig, rig.login)
    _assert_answered(rig, answers, report)
    assert rig.users_in(answers[0].text) == {rig.login}, report
