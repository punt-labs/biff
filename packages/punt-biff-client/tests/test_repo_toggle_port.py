"""The concrete toggle the CLI builds offers the calls the MCP server makes."""

from __future__ import annotations

import inspect

import pytest

from biff.client.repo_toggle_port import RepoToggle
from biff.commands.repo_toggle import EnablementToggle


@pytest.mark.parametrize("method", ["enable", "disable"])
def test_the_enablement_toggle_takes_the_arguments_the_port_names(
    method: str,
) -> None:
    port = inspect.signature(getattr(RepoToggle, method)).parameters
    concrete = inspect.signature(getattr(EnablementToggle, method)).parameters
    assert set(port) <= set(concrete)
