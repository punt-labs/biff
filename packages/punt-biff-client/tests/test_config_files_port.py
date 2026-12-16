"""Tests for ``biff.client.config_files_port``."""

from __future__ import annotations

import inspect

import pytest

from biff.client.config_files_port import ConfigFiles
from biff.commands.yaml_config_files import YamlConfigFiles

_METHODS = ["shared", "personal", "save", "relay_section", "layers_error"]


def _asked() -> set[str]:
    return {
        name
        for name, value in vars(ConfigFiles).items()
        if not name.startswith("_") and callable(value)
    }


def test_the_port_asks_for_exactly_the_config_calls_the_tools_make() -> None:
    assert _asked() == set(_METHODS)


@pytest.mark.parametrize("method", _METHODS)
def test_the_yaml_files_take_the_arguments_the_port_names(method: str) -> None:
    port = inspect.signature(getattr(ConfigFiles, method)).parameters
    concrete = inspect.signature(getattr(YamlConfigFiles, method)).parameters
    assert {name: p.kind for name, p in port.items() if name != "self"} == {
        name: p.kind for name, p in concrete.items() if name != "self"
    }
