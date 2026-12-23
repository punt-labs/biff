"""Exercise declarations the proxy must not collapse to a single identity."""

from __future__ import annotations

import pytest
from starlette.datastructures import Headers

from biff.daemon.mcp.proxy_identity import valid_directory, validate_headers


@pytest.mark.parametrize("value", [None, 1, "", "relative", "/work\x00/repo"])
def test_directory_requires_an_absolute_path_string(value: object) -> None:
    assert not valid_directory(value)
    assert valid_directory('/work/a "quoted" path')


@pytest.mark.parametrize("name", ["session", "run", "cwd"])
def test_duplicate_routing_values_are_not_an_identity(name: str) -> None:
    fields = {"session": "alpha", "run": "1", "cwd": '/work/a "quoted" path'}
    raw = [(f"x-biff-{key}".encode(), value.encode()) for key, value in fields.items()]
    validate_headers(Headers(raw=raw))
    repeated = (f"x-biff-{name}".encode(), fields[name].encode())
    with pytest.raises(ValueError, match="duplicate"):
        validate_headers(Headers(raw=[*raw, repeated]))


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("User", "kai"),
        ("Cwd", "relative"),
        ("Cwd", "/work\x00/repo"),
        ("Run", "/"),
        ("Session", "../session"),
        ("Session", ""),
    ],
)
def test_invalid_routing_is_not_a_request_for_defaults(name: str, value: str) -> None:
    with pytest.raises(ValueError):
        validate_headers(Headers({f"X-Biff-{name}": value}))
