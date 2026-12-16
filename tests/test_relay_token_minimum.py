"""A short relay token loads and is never a reason to hide an unrelated message."""

from __future__ import annotations

import inspect
import logging
from pathlib import Path
from typing import Final

import pytest

from biff.client.errors import DaemonError
from biff.wire import relay_seed
from biff.wire.config import resolve_relay_config
from biff.wire.frame_reply import ErrorCode

# Lowercase words that occur inside the messages below, so a substring match on
# them would damage a real error; lengths 1, 3, 4 and 7.
_SHORT: Final = {1: "e", 3: "ref", 4: "fuse", 7: "connect"}
_LONG: Final = {8: "Z" * 8, 9: "Z" * 9}
_ALL: Final = {**_SHORT, **_LONG}

_REFUSED: Final = "relay refused: connection refused by host"
_VIOLATION: Final = "Authorization Violation"


def _said(text: str) -> str:
    return str(DaemonError(ErrorCode.INTERNAL, text))


def _repo(tmp_path: Path, local: str | None = None) -> Path:
    (tmp_path / ".git").mkdir()
    if local is not None:
        biff_dir = tmp_path / ".punt-labs" / "biff"
        biff_dir.mkdir(parents=True)
        (biff_dir / "config.local.yaml").write_text(local)
    return tmp_path


@pytest.mark.parametrize("length", list(_ALL))
@pytest.mark.parametrize("message", [_REFUSED, _VIOLATION])
def test_a_message_without_the_token_as_a_word_is_never_changed(
    length: int, message: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BIFF_RELAY_TOKEN", _ALL[length])

    assert _said(message) == message


@pytest.mark.parametrize("length", [4, 7])
def test_text_with_a_medium_token_as_a_word_is_withheld_naming_the_fix(
    length: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = "Q" * length
    monkeypatch.setenv("BIFF_RELAY_TOKEN", token)

    said = _said(f"auth failed for {token} at relay")

    assert (
        token in said,
        "withheld" in said,
        "BIFF_RELAY_TOKEN" in said,
        "lengthen" in said,
    ) == (False, True, True, True)


@pytest.mark.parametrize("length", [4, 7])
def test_a_medium_token_inside_a_longer_word_does_not_withhold(
    length: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = "Q" * length
    monkeypatch.setenv("BIFF_RELAY_TOKEN", token)
    text = f"saw x{token}y and {token}z and w{token}"

    assert _said(text) == text


@pytest.mark.parametrize("length", [1, 3])
def test_a_token_under_four_characters_is_left_alone_even_as_a_word(
    length: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = "Q" * length
    monkeypatch.setenv("BIFF_RELAY_TOKEN", token)
    text = f"auth failed for {token} at relay"

    assert _said(text) == text


@pytest.mark.parametrize("length", [8, 9])
def test_a_long_token_is_masked_in_place(
    length: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = "Z" * length
    monkeypatch.setenv("BIFF_RELAY_TOKEN", token)

    assert _said(f"bad {token}!") == "bad [redacted]!"


def test_a_short_secret_overlapping_a_long_one_withholds_when_it_stands_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("BIFF_RELAY_TOKEN", "AAAABBBB")
    monkeypatch.setenv("BIFF_RELAY_NKEYS_SEED", "BBBB")

    inside = _said("x AAAABBBB y")
    alone = _said("x AAAABBBB y BBBB z")

    assert (inside, "withheld" in alone, "BIFF_RELAY_NKEYS_SEED" in alone) == (
        "x [redacted] y",
        True,
        True,
    )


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
    expected = "s3cret"
    assert auth.token == expected


@pytest.mark.parametrize(
    ("length", "claim"),
    [(1, "shorter than 4 characters and gives no protection"), (6, "weak")],
)
def test_a_short_token_is_warned_about_once_without_its_value(
    length: int,
    claim: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(relay_seed, "_WARNED", set[str]())
    monkeypatch.setenv("BIFF_RELAY_URL", "tls://relay.example:4222")
    monkeypatch.setenv("BIFF_RELAY_TOKEN", "Q" * length)

    with caplog.at_level(logging.WARNING, logger="biff.wire.relay_seed"):
        resolve_relay_config(_repo(tmp_path))
        resolve_relay_config(tmp_path)

    said = [r.getMessage() for r in caplog.records]
    assert (
        len(said),
        "BIFF_RELAY_TOKEN" in said[0],
        claim in said[0],
        "Q" * length in said[0],
    ) == (1, True, True, False)


def test_a_long_token_is_not_warned_about(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(relay_seed, "_WARNED", set[str]())
    monkeypatch.setenv("BIFF_RELAY_URL", "tls://relay.example:4222")
    monkeypatch.setenv("BIFF_RELAY_TOKEN", "Z" * 8)

    with caplog.at_level(logging.WARNING, logger="biff.wire.relay_seed"):
        resolve_relay_config(_repo(tmp_path))

    assert caplog.records == []


@pytest.mark.parametrize(
    ("text", "withheld"),
    [
        ("tok1234%2Fx", True),
        ("tok1234\\nrest", True),
        ("\\ntok1234", True),
        ("x%2Ftok1234%2Fy", True),
        ("tok1234\\u0041x", True),
        ("tok1234A", False),
        ("Atok1234", False),
        ("longtok1234word", False),
        ("tok1234n", False),
    ],
)
def test_an_escape_next_to_a_medium_token_is_a_delimiter_but_a_letter_is_not(
    text: str, *, withheld: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BIFF_RELAY_TOKEN", "tok1234")

    assert ("withheld" in _said(text), "tok1234" in _said(text)) == (
        withheld,
        not withheld,
    )


@pytest.mark.parametrize(
    ("secret", "level"),
    [
        ("a", relay_seed.WeakLevel.UNPROTECTED),
        ("abc", relay_seed.WeakLevel.UNPROTECTED),
        ("abcd", relay_seed.WeakLevel.WEAK),
        ("abcdefg", relay_seed.WeakLevel.WEAK),
        ("abcdefgh", relay_seed.WeakLevel.NONE),
    ],
)
def test_weakness_is_decided_from_length_alone(
    secret: str, level: relay_seed.WeakLevel
) -> None:
    assert relay_seed.SecretStrength.weakness(secret) is level


@pytest.mark.parametrize("secret", ["Z", "Zq8", "Zq8v", "Zq8vKd3"])
def test_the_warning_record_carries_no_character_of_the_secret(
    secret: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(relay_seed, "_WARNED", set[str]())

    with caplog.at_level(logging.WARNING, logger="biff.wire.relay_seed"):
        relay_seed.SecretStrength.warn(
            "BIFF_RELAY_TOKEN", relay_seed.SecretStrength.weakness(secret)
        )

    (record,) = caplog.records
    assert (record.args, secret in record.getMessage()) == (
        ("BIFF_RELAY_TOKEN",),
        False,
    )


def test_warn_takes_no_secret_value() -> None:
    names = inspect.signature(relay_seed.SecretStrength.warn).parameters
    assert list(names) == ["setting", "level"]
