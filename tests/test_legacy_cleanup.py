"""``LegacyCleanup``: legacy rules in the settings file a grant does not own."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from biff.plugins.claude_code.legacy_cleanup import LegacyCleanup
from biff.plugins.claude_code.permission_change import PermissionChange
from tests.test_enablement import _make_repo  # pyright: ignore[reportPrivateUsage]

if TYPE_CHECKING:
    from pathlib import Path

_STALE = ("Bash(biff serve)", "Bash(biff serve:*)")


def _seed(root: Path, name: str) -> None:
    (root / ".claude").mkdir(exist_ok=True)
    (root / ".claude" / name).write_text(
        json.dumps({"permissions": {"ask": ["Bash(ls:*)", *_STALE]}})
    )


def test_a_project_grant_without_a_local_file_changes_nothing(tmp_path: Path) -> None:
    change = PermissionChange(changed=("A",))
    assert LegacyCleanup(tmp_path).after_project_grant(change) == change


def test_a_project_grant_strips_an_untracked_local_file(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path)
    _seed(repo, "settings.local.json")
    result = LegacyCleanup(repo).after_project_grant(PermissionChange())
    assert result.stripped == tuple(("settings.local.json", r) for r in _STALE)


def test_a_local_grant_names_the_rules_left_in_the_tracked_file(
    tmp_path: Path,
) -> None:
    _seed(tmp_path, "settings.json")
    result = LegacyCleanup(tmp_path).after_local_grant(PermissionChange())
    assert result.left_in_shared == _STALE


def test_a_local_grant_never_writes_the_tracked_file(tmp_path: Path) -> None:
    _seed(tmp_path, "settings.json")
    before = (tmp_path / ".claude" / "settings.json").read_bytes()
    LegacyCleanup(tmp_path).after_local_grant(PermissionChange())
    assert (tmp_path / ".claude" / "settings.json").read_bytes() == before
