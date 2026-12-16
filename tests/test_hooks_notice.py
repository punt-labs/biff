"""The notice every surface prints when no git hooks directory can be resolved."""

from __future__ import annotations

from biff.commands.hooks_notice import HOOKS_DIR_UNRESOLVED_NOTICE


def test_notice_names_the_two_causes_and_the_outcome() -> None:
    assert "not a git repository" in HOOKS_DIR_UNRESOLVED_NOTICE
    assert "git is not on PATH" in HOOKS_DIR_UNRESOLVED_NOTICE
    assert "no git hooks were deployed" in HOOKS_DIR_UNRESOLVED_NOTICE
