"""A relay token must be long enough to mask; one that is not is refused at load."""

from __future__ import annotations

from pathlib import Path
from typing import Final

import pytest

from biff.client.connection import DaemonError
from biff.config import resolve_relay_config
from biff.frame_reply import ErrorCode

_MINIMUM: Final = 8


def _repo(tmp_path: Path, local: str | None = None) -> Path:
    (tmp_path / ".git").mkdir()
    if local is not None:
        biff_dir = tmp_path / ".punt-labs" / "biff"
        biff_dir.mkdir(parents=True)
        (biff_dir / "config.local.yaml").write_text(local)
    return tmp_path


@pytest.mark.parametrize(
    ("length", "withheld"),
    [(1, True), (4, True), (7, True), (8, False), (9, False)],
)
def test_a_refusal_is_withheld_whole_for_a_short_token_and_masked_for_a_long_one(
    length: int, withheld: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = ("Q" * length) if length < _MINIMUM else ("Z" * length)
    monkeypatch.setenv("BIFF_RELAY_TOKEN", token)

    said = str(DaemonError(ErrorCode.INTERNAL, f"auth failed for {token} at relay"))

    assert (
        token in said,
        "withheld" in said,
        "at relay" in said,
    ) == (False, withheld, not withheld)


@pytest.mark.parametrize("length", [1, 4, 7])
def test_a_short_token_in_the_environment_is_refused_naming_only_the_variable(
    length: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = "Q" * length
    monkeypatch.setenv("BIFF_RELAY_URL", "tls://relay.example:4222")
    monkeypatch.setenv("BIFF_RELAY_TOKEN", token)

    with pytest.raises(SystemExit) as refused:
        resolve_relay_config(_repo(tmp_path))

    said = str(refused.value)
    assert (token in said, "BIFF_RELAY_TOKEN" in said, str(_MINIMUM) in said) == (
        False,
        True,
        True,
    )


def test_a_short_token_in_a_config_file_is_refused_naming_only_the_key(
    tmp_path: Path,
) -> None:
    repo = _repo(
        tmp_path, "relay:\n  url: tls://relay.example:4222\n  token: QQQQQQQ\n"
    )

    with pytest.raises(SystemExit) as refused:
        resolve_relay_config(repo)

    said = str(refused.value)
    assert ("QQQQQQQ" in said, "relay.token" in said, str(_MINIMUM) in said) == (
        False,
        True,
        True,
    )


def test_a_token_of_the_minimum_length_is_accepted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BIFF_RELAY_URL", "tls://relay.example:4222")
    monkeypatch.setenv("BIFF_RELAY_TOKEN", "Z" * _MINIMUM)

    _url, auth, _tls = resolve_relay_config(_repo(tmp_path))

    assert auth is not None
    assert auth.token == "Z" * _MINIMUM
