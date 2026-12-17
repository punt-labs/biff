"""Callers of the enablement markers other than the server say what they cannot read."""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Callable, Iterator
from functools import partial
from pathlib import Path

import pytest

from biff.claude_code import _hook_entry
from biff.claude_code.hook import run_pre_tool_use
from biff.claude_code.hook_enablement import is_biff_enabled
from biff.commands import doctor
from biff.commands.checkout_deployments import GitCheckoutDeployments
from biff.daemon.stores.relay_select import RelaySelector
from biff.harness.contract import CheckResult
from biff.harness.deployments_port import CheckoutDeployments
from biff.relay import LocalRelay
from biff.wire.models import BiffConfig


@pytest.fixture
def unreadable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    if os.geteuid() == 0:
        pytest.skip("root reads any directory")
    monkeypatch.setattr("biff.wire._stdlib.biff_on_path", lambda: True)
    directory = tmp_path / ".punt-labs" / "biff"
    directory.mkdir(parents=True)
    (directory / "enabled").write_text("")
    directory.chmod(0)
    monkeypatch.setattr(doctor, "find_git_root", lambda: tmp_path)
    monkeypatch.setattr("biff.wire.git_root.find_git_root", lambda: tmp_path)
    yield tmp_path
    directory.chmod(0o700)


def test_doctor_names_the_marker_it_cannot_read(unreadable: Path) -> None:
    result = doctor._check_enabled(GitCheckoutDeployments())

    assert (
        result.passed,
        str(unreadable / ".punt-labs" / "biff") in result.message,
    ) == (
        False,
        True,
    )


def test_doctor_fails_the_required_enabled_check_on_an_unreadable_marker(
    unreadable: Path,
) -> None:
    del unreadable

    assert doctor._check_enabled(GitCheckoutDeployments()).required is True


@pytest.mark.parametrize("check", [doctor._check_git_hooks, doctor._check_ci_workflow])
def test_the_project_scope_checks_say_the_enablement_is_unreadable(
    unreadable: Path, check: Callable[[CheckoutDeployments], CheckResult]
) -> None:
    message = check(GitCheckoutDeployments()).message

    assert message.startswith("skipped (enablement unreadable: ")
    assert str(unreadable / ".punt-labs" / "biff") in message


def test_a_hook_logs_the_marker_it_cannot_read(
    unreadable: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="biff.wire._stdlib"):
        enabled = is_biff_enabled()

    assert (enabled, str(unreadable / ".punt-labs" / "biff") in caplog.text) == (
        False,
        True,
    )


def test_the_selector_picks_a_local_relay_without_a_relay_url(tmp_path: Path) -> None:
    relay = RelaySelector(BiffConfig(user="kai", repo_name="r"), tmp_path).select()

    assert isinstance(relay, LocalRelay)


@pytest.fixture(params=["entry", "handler"])
def plan_gate(request: pytest.FixtureRequest) -> Callable[[], None]:
    """Both ways the plan gate is run: the ``biff-hook`` dispatcher and directly."""
    if request.param == "entry":
        return partial(_hook_entry._dispatch_cc, "pre-tool-use")
    return run_pre_tool_use


def test_the_plan_gate_denies_when_it_cannot_read_the_marker(
    unreadable: Path,
    plan_gate: Callable[[], None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    plan_gate()

    reply = json.loads(capsys.readouterr().out)["hookSpecificOutput"]
    assert (
        reply["permissionDecision"],
        str(unreadable / ".punt-labs" / "biff") in reply["permissionDecisionReason"],
    ) == ("deny", True)


def test_another_hook_stays_off_when_it_cannot_read_the_marker(
    unreadable: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    del unreadable

    _hook_entry._dispatch_cc("post-bash")

    assert capsys.readouterr().out == ""
