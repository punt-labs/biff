"""The factory that wires the stored-session adapters into a selector."""

from __future__ import annotations

from typing import TYPE_CHECKING

from biff.config import ResolvedConfig
from biff.daemon.session_pointer import CurrentPointer
from biff.daemon.session_store import CliSessionStore
from biff.models import BiffConfig
from biff.session_selector_factory import SessionSelectorFactory

if TYPE_CHECKING:
    from pathlib import Path


def test_selector_carries_identity_repo_and_common_root(tmp_path: Path) -> None:
    main, worktree = tmp_path / "main", tmp_path / "wt"
    main.mkdir()
    worktree.mkdir()
    resolved = ResolvedConfig(
        config=BiffConfig(user="kai", repo_name="biff"),
        data_dir=tmp_path,
        repo_root=worktree,
        repo_common_root=main,
    )
    factory = SessionSelectorFactory(
        CliSessionStore.default(), CurrentPointer.default()
    )

    selector = factory.selector(resolved)

    assert (selector.user, selector.repo) == ("kai", "biff")
    assert selector.repo_root == main


def test_default_factory_wires_the_default_adapters(tmp_path: Path) -> None:
    resolved = ResolvedConfig(
        config=BiffConfig(user="kai", repo_name="biff"),
        data_dir=tmp_path,
        repo_root=tmp_path,
        repo_common_root=tmp_path,
    )

    selector = SessionSelectorFactory.default().selector(resolved)

    assert isinstance(selector.store, CliSessionStore)
    assert isinstance(selector.pointer, CurrentPointer)
