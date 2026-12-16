"""The factory that wires the stored-session adapters into a selector."""

from __future__ import annotations

from typing import TYPE_CHECKING

from biff.commands import session_selector_factory as selector_factory
from biff.commands.session_selector_factory import SessionSelectorFactory
from biff.wire.config import ResolvedConfig
from biff.wire.models import BiffConfig
from biff.wire.session_pointer import CurrentPointer
from biff.wire.session_store import CliSessionStore

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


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


def test_the_cli_selector_loads_the_user_and_repo_from_the_start_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    resolved = ResolvedConfig(
        config=BiffConfig(user="kai", repo_name="biff"),
        data_dir=tmp_path,
        repo_root=tmp_path,
        repo_common_root=tmp_path,
    )
    seen: dict[str, object] = {}

    def load(*, user_override: str | None, start: Path | None) -> ResolvedConfig:
        seen.update(user_override=user_override, start=start)
        return resolved

    monkeypatch.setattr(selector_factory, "load_cli_config", load)

    selector = SessionSelectorFactory.cli_selector("eric", tmp_path)

    assert seen == {"user_override": "eric", "start": tmp_path}
    assert selector.user == "kai"
    assert selector.repo == "biff"
