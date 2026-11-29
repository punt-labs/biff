"""A short relay token loads; only text that would show it is withheld."""

from __future__ import annotations

from pathlib import Path
from typing import Final

import pytest

from biff.client.connection import DaemonError
from biff.config import resolve_relay_config
from biff.frame_reply import ErrorCode

_FLOOR: Final = 8


def _repo(tmp_path: Path, local: str | None = None) -> Path:
    (tmp_path / ".git").mkdir()
    if local is not None:
        biff_dir = tmp_path / ".punt-labs" / "biff"
        biff_dir.mkdir(parents=True)
        (biff_dir / "config.local.yaml").write_text(local)
    return tmp_path


@pytest.mark.parametrize(
    ("length", "withheld"),
    [(1, True), (4, True), (6, True), (7, True), (8, False), (9, False)],
)
def test_text_showing_a_short_token_is_withheld_whole_and_a_long_one_is_masked(
    length: int, withheld: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = ("Q" * length) if length < _FLOOR else ("Z" * length)
    monkeypatch.setenv("BIFF_RELAY_TOKEN", token)

    said = str(DaemonError(ErrorCode.INTERNAL, f"auth failed for {token} at relay"))

    assert (token in said, "withheld" in said, "at relay" in said) == (
        False,
        withheld,
        not withheld,
    )


def test_text_that_does_not_show_a_short_token_is_left_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("BIFF_RELAY_TOKEN", "s3cret")
    said = "relay settings must equal biffd's: BIFF_RELAY_TOKEN differs"

    assert str(DaemonError(ErrorCode.BAD_HELLO, said)) == said


@pytest.mark.parametrize("length", [1, 6, 7])
def test_a_short_token_in_the_environment_loads(
    length: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BIFF_RELAY_URL", "tls://relay.example:4222")
    monkeypatch.setenv("BIFF_RELAY_TOKEN", "Q" * length)

    _url, auth, _tls = resolve_relay_config(_repo(tmp_path))

    assert auth is not None
    assert auth.token == "Q" * length


def test_a_short_token_in_a_config_file_loads_as_the_install_guide_shows(
    tmp_path: Path,
) -> None:
    repo = _repo(
        tmp_path, 'relay:\n  url: tls://relay.example:4222\n  token: "s3cret"\n'
    )

    _url, auth, _tls = resolve_relay_config(repo)

    assert auth is not None
    assert auth.token == "s3cret"
