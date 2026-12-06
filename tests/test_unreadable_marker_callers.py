"""Callers of the enablement markers other than the server say what they cannot read."""

from __future__ import annotations

import logging
import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from biff import doctor
from biff.models import BiffConfig
from biff.plugins.claude_code import hook
from biff.relay import LocalRelay
from biff.relay_select import RelaySelector


@pytest.fixture
def unreadable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    if os.geteuid() == 0:
        pytest.skip("root reads any directory")
    monkeypatch.setattr("biff._stdlib.biff_on_path", lambda: True)
    directory = tmp_path / ".punt-labs" / "biff"
    directory.mkdir(parents=True)
    (directory / "enabled").write_text("")
    directory.chmod(0)
    monkeypatch.setattr(doctor, "find_git_root", lambda: tmp_path)
    monkeypatch.setattr("biff._stdlib.find_git_root", lambda: tmp_path)
    yield tmp_path
    directory.chmod(0o700)


def test_doctor_names_the_marker_it_cannot_read(unreadable: Path) -> None:
    result = doctor._check_enabled()

    assert (
        result.passed,
        str(unreadable / ".punt-labs" / "biff") in result.message,
    ) == (
        False,
        True,
    )


def test_the_project_scope_checks_skip_an_unreadable_marker(unreadable: Path) -> None:
    result = doctor._check_git_hooks()

    assert result.message == "skipped (project scope not active)"


def test_a_hook_logs_the_marker_it_cannot_read(
    unreadable: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="biff._stdlib"):
        enabled = hook._is_biff_enabled()

    assert (enabled, str(unreadable / ".punt-labs" / "biff") in caplog.text) == (
        False,
        True,
    )


def test_the_selector_picks_a_local_relay_without_a_relay_url(tmp_path: Path) -> None:
    relay = RelaySelector(BiffConfig(user="kai", repo_name="r"), tmp_path).select()

    assert isinstance(relay, LocalRelay)
