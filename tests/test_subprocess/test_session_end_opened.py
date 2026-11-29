"""A session opened on a real biffd is ended by the real session-end hook process."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from tests.test_subprocess.test_session_end_exit import run_hook

if TYPE_CHECKING:
    from pathlib import Path

    from tests.test_subprocess.conftest import Biffd

pytestmark = pytest.mark.subprocess

_SESSION = "sess-opened-1"


def _files(biffd: Biffd) -> tuple[bool, bool]:
    """Whether the opener's handle and active marker are on disk."""
    base = biffd.home / ".punt-labs" / "biff"
    handle = base / "sessions" / _SESSION / "handle"
    active = base / "active"
    return handle.exists(), active.exists() and any(active.iterdir())


def test_ending_an_opened_session_removes_what_the_open_left(
    biffd: Biffd, repo: Path
) -> None:
    opened = run_hook(biffd, repo, "session-start", session_id=_SESSION)
    left = _files(biffd)

    ended = run_hook(biffd, repo, "session-end", session_id=_SESSION)

    assert (opened.returncode, left) == (0, (True, True)), opened.stderr
    assert (ended.returncode, _files(biffd)) == (0, (False, False)), ended.stderr
