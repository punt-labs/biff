"""Both spellings of ``--user`` reach biffd; only one is the launch's own caller."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, cast

import pytest

from biff.server import entrypoints
from biff.server.entrypoints import McpServerOptions

if TYPE_CHECKING:
    from biff.client.config_files_port import ConfigFiles
    from biff.client.repo_toggle_port import RepoToggle
    from biff.client.status_display import StatusDisplay


class _Builder:
    """Stands in for the server builder and keeps what it was given."""

    built: list[tuple[str | None, str | None]]

    def __new__(
        cls,
        _resolved: object,
        options: McpServerOptions,
        named_user: str | None,
        *_: object,
    ) -> Self:
        self = super().__new__(cls)
        _Builder.built.append((options.user, named_user))
        return self

    def create_server(self) -> object:
        return object()


def _no_config(*, user_override: str | None) -> object:
    return user_override


@pytest.fixture
def built(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str | None, str | None]]:
    _Builder.built = []
    monkeypatch.setattr(entrypoints, "McpServerBuilder", _Builder)
    monkeypatch.setattr(entrypoints, "load_mcp_config", _no_config)
    return _Builder.built


def _create(options: McpServerOptions, default_user: str | None) -> None:
    options.create_server(
        cast("RepoToggle", None),
        cast("ConfigFiles", None),
        cast("StatusDisplay", None),
        default_user=default_user,
    )


def test_the_root_user_option_is_told_to_biffd_but_is_not_the_caller(
    built: list[tuple[str | None, str | None]],
) -> None:
    # `biff --user kai mcp`: biffd names the session kai, but unstamped calls
    # stay refused; only `biff mcp --user` is the launch's own caller.
    _create(McpServerOptions(user=None), "kai")
    assert built == [(None, "kai")]


def test_the_mcp_user_option_wins_and_is_the_caller(
    built: list[tuple[str | None, str | None]],
) -> None:
    _create(McpServerOptions(user="eric"), "kai")
    assert built == [("eric", "eric")]


def test_no_user_option_leaves_the_user_to_biffd(
    built: list[tuple[str | None, str | None]],
) -> None:
    _create(McpServerOptions(user=None), None)
    assert built == [(None, None)]
