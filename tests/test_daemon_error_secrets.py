"""A refusal from biffd never repeats a relay secret the client holds."""

from __future__ import annotations

import json
from typing import Final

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
