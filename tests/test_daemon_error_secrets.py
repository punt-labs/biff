"""A refusal from biffd never repeats a relay secret the client holds."""

from __future__ import annotations

import json
import re
from typing import Final
from urllib.parse import quote

import pytest

from biff.client.connection import DaemonError
from biff.frame_reply import ErrorCode

_TOKEN: Final = "tok-client-0123456789"


def _set(monkeypatch: pytest.MonkeyPatch, **env: str) -> None:
    for name, value in env.items():
        monkeypatch.setenv(name, value)


def _said(text: str) -> str:
    return str(DaemonError(ErrorCode.INTERNAL, text))


@pytest.mark.parametrize(
    ("said", "secret"),
    [
        (f"cannot reach the relay: auth failed for {_TOKEN}", _TOKEN),
        (f"hello failed in biffd: {_TOKEN}", _TOKEN),
        ("cannot reach nats://kai:hunter2-pass@relay.example:4222", "hunter2-pass"),
    ],
    ids=["token-in-relay-error", "token-in-hello-error", "url-password"],
)
def test_a_refusal_never_repeats_the_clients_relay_secrets(
    said: str, secret: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set(
        monkeypatch,
        BIFF_RELAY_TOKEN=_TOKEN,
        BIFF_RELAY_URL="nats://kai:hunter2-pass@relay.example:4222",
    )

    refused = DaemonError(ErrorCode.INTERNAL, said)

    assert (secret in str(refused), secret in refused.message) == (False, False)


def test_a_refusal_without_a_secret_is_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set(monkeypatch, BIFF_RELAY_TOKEN=_TOKEN)
    said = "this process's relay settings must equal biffd's: BIFF_RELAY_TOKEN"

    assert _said(said) == said


def test_the_longer_secret_is_masked_whole_when_two_overlap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Masking the shorter first left "[redacted]ij" of the password.
    _set(
        monkeypatch,
        BIFF_RELAY_TOKEN="abcdefgh",
        BIFF_RELAY_URL="nats://kai:abcdefghij@relay.example:4222",
    )

    assert _said("pw=abcdefghij") == "pw=[redacted]"


def test_a_percent_encoded_password_is_masked_in_both_forms(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set(monkeypatch, BIFF_RELAY_URL="nats://kai:p%40ss%20word%21x@relay.example:4222")

    said = _said("url nats://kai:p%40ss%20word%21x@h and password p@ss word!x")

    assert ("p%40ss" in said, "p@ss word" in said) == (False, False)


def test_a_token_is_masked_in_its_escaped_forms(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token = 'tok"en\\0123456789'
    _set(monkeypatch, BIFF_RELAY_TOKEN=token)

    said = _said(f"{token!r} and {json.dumps(token)} and {token}")

    assert ("0123456789" in said, "tok" in said.replace("[redacted]", "")) == (
        False,
        False,
    )


@pytest.mark.parametrize(
    "variable",
    ["BIFF_RELAY_NKEYS_SEED", "BIFF_RELAY_USER_CREDENTIALS"],
)
def test_the_credential_values_are_masked_too(
    variable: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set(monkeypatch, **{variable: "/home/kai/secret-seed-file.nk"})

    assert "secret-seed-file" not in _said("cannot read /home/kai/secret-seed-file.nk")


def test_a_secret_too_short_to_mask_withholds_the_text_instead(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Masking the one character "a" would rewrite every word that has one.
    _set(monkeypatch, BIFF_RELAY_TOKEN="a")

    said = _said("banana failed")

    assert ("banana" in said, "withheld" in said) == (False, True)


def test_a_slash_in_the_token_is_masked_as_urllib_quotes_it_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token = "abc/def+ghi-jkl"
    _set(monkeypatch, BIFF_RELAY_TOKEN=token)

    said = _said(f"saw {quote(token)} and {quote(token, safe='')}")

    assert ("abc" in said, "def" in said) == (False, False)


def test_a_lowercase_percent_encoding_is_masked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token = "abc/def+ghi-jkl"
    _set(monkeypatch, BIFF_RELAY_TOKEN=token)
    lowered = re.sub(
        r"%[0-9A-F]{2}", lambda m: m.group().lower(), quote(token, safe="")
    )

    assert "def" not in _said(f"saw {lowered}")


def test_a_json_string_escaped_twice_is_masked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token = 'tok"en\\0123456789'
    _set(monkeypatch, BIFF_RELAY_TOKEN=token)
    twice = json.dumps(json.dumps(token))[1:-1]

    assert "0123456789" not in _said(f"saw {twice}")


def test_overlapping_secrets_are_masked_as_one_run_over_the_original_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Taking one out first left "[redacted]CCCC" of the second.
    _set(
        monkeypatch,
        BIFF_RELAY_TOKEN="AAAABBBB",
        BIFF_RELAY_NKEYS_SEED="BBBBCCCC",
    )

    assert _said("saw AAAABBBBCCCC here") == "saw [redacted] here"


def test_a_secret_cut_at_the_end_of_a_string_is_masked_from_eight_characters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token = "abcdefghijklmnop"
    _set(monkeypatch, BIFF_RELAY_TOKEN=token)

    cut = _said("closed: abcdefghij")
    short = _said("closed: abcdefg")

    assert (cut, short) == ("closed: [redacted]", "closed: abcdefg")
