"""The one definition of the lock ignore rule, shared by activation and rollback."""

from __future__ import annotations

from typing import TYPE_CHECKING

import biff.commands.enablement_artifacts as _enablement_artifacts
from biff.commands.enablement_artifacts import CheckoutArtifacts
from biff.commands.personal_targets import IGNORE_RULES, LOCK_IGNORE_RULE
from biff.wire.marker_paths import Scope
from tests.test_enablement import _make_repo  # pyright: ignore[reportPrivateUsage]

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def test_the_lock_rule_is_one_member_of_the_project_rules() -> None:
    assert LOCK_IGNORE_RULE in IGNORE_RULES


def test_the_artifacts_module_keeps_no_copy_of_the_rule() -> None:
    names = vars(_enablement_artifacts)
    assert "_LOCK_RULE" not in names
    assert names["LOCK_IGNORE_RULE"] is LOCK_IGNORE_RULE


def test_the_stray_lock_path_writes_the_shared_rule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_repo(tmp_path)
    (repo / ".claude").mkdir()
    (repo / ".claude" / ".settings.json.punt-import.lock").write_text("")
    monkeypatch.setattr(_enablement_artifacts, "LOCK_IGNORE_RULE", ".changed.lock")
    CheckoutArtifacts(repo, Scope.PROJECT).ignore_stray_locks()
    assert (repo / ".gitignore").read_text() == ".changed.lock\n"
