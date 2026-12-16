"""Tests for ``biff.wire._stdlib``: the stdlib-only helpers hook entry points use."""

from __future__ import annotations

from pathlib import Path

from biff.wire._stdlib import is_lux_enabled
from tests.git_checkout import make_repo, run_git


class TestIsLuxEnabled:
    """The lux display setting lives in the main checkout, not a linked worktree."""

    def test_lux_display_prefers_main_personal_setting(self, tmp_path: Path) -> None:
        repo = make_repo(tmp_path / "repo")
        worktree = tmp_path / "linked worktree"
        run_git(repo, "worktree", "add", "--detach", str(worktree))

        local = repo / ".punt-labs" / "local" / "lux" / "display.local.md"
        local.parent.mkdir(parents=True)

        local.write_text('---\ndisplay: "n"\n---\n')
        assert not is_lux_enabled(worktree)
        local.write_text('---\ndisplay: "y"\n---\n')
        assert is_lux_enabled(repo)
        assert is_lux_enabled(worktree)
        local.unlink()
        assert not is_lux_enabled(worktree)
