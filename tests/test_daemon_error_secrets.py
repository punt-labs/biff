"""A refusal from biffd never repeats a relay secret the client holds."""

from __future__ import annotations

import json
import pickle
import re
from typing import Final
from urllib.parse import quote

import pytest

from biff.client.errors import DaemonError
from biff.wire.frame_reply import ErrorCode

_ABCDEFGH = "abcdefgh"
_A = "a"
_AAAABBBB = "AAAABBBB"
_WEAK_PHRASE = "pass123"

_BEARER: Final = "tok-client-0123456789"


_START_WITHHELD: Final = (
    "details withheld: part of a relay secret would be shown; "
    "the message was withheld, see the biffd log"
)


def _set(monkeypatch: pytest.MonkeyPatch, **env: str) -> None:
    for name, value in env.items():
        monkeypatch.setenv(name, value)


def _said(text: str) -> str:
    return str(DaemonError(ErrorCode.INTERNAL, text))


@pytest.mark.parametrize(
    ("said", "secret"),
    [
        (f"cannot reach the relay: auth failed for {_BEARER}", _BEARER),
        (f"hello failed in biffd: {_BEARER}", _BEARER),
        ("cannot reach nats://kai:hunter2-pass@relay.example:4222", "hunter2-pass"),
    ],
    ids=["token-in-relay-error", "token-in-hello-error", "url-password"],
)
def test_a_refusal_never_repeats_the_clients_relay_secrets(
    said: str, secret: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set(
        monkeypatch,
        BIFF_RELAY_TOKEN=_BEARER,
        BIFF_RELAY_URL="nats://kai:hunter2-pass@relay.example:4222",
    )

    refused = DaemonError(ErrorCode.INTERNAL, said)

    assert (
        secret in str(refused),
        secret in repr(refused),
        secret in repr(refused.args),
        secret.encode() in pickle.dumps(refused),
    ) == (False, False, False, False)


def test_a_refusal_without_a_secret_is_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set(monkeypatch, BIFF_RELAY_TOKEN=_BEARER)
    said = "this process's relay settings must equal biffd's: BIFF_RELAY_TOKEN"

    assert _said(said) == said


def test_the_longer_secret_is_masked_whole_when_two_overlap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Masking the shorter first left "[redacted]ij" of the password.
    _set(
        monkeypatch,
        BIFF_RELAY_TOKEN=_ABCDEFGH,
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
    bearer = 'tok"en\\0123456789'
    _set(monkeypatch, BIFF_RELAY_TOKEN=bearer)

    said = _said(f"{bearer!r} and {json.dumps(bearer)} and {bearer}")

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


def test_a_one_character_secret_leaves_every_message_as_it_is(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # It cannot be told from ordinary text, and hiding "banana" would hide errors.
    _set(monkeypatch, BIFF_RELAY_TOKEN=_A)

    assert _said("banana failed") == "banana failed"


def test_a_slash_in_the_token_is_masked_as_urllib_quotes_it_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bearer = "abc/def+ghi-jkl"
    _set(monkeypatch, BIFF_RELAY_TOKEN=bearer)

    said = _said(f"saw {quote(bearer)} and {quote(bearer, safe='')}")

    assert ("abc" in said, "def" in said) == (False, False)


def test_a_lowercase_percent_encoding_is_masked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bearer = "abc/def+ghi-jkl"
    _set(monkeypatch, BIFF_RELAY_TOKEN=bearer)
    lowered = re.sub(
        r"%[0-9A-F]{2}", lambda m: m.group().lower(), quote(bearer, safe="")
    )

    assert "def" not in _said(f"saw {lowered}")


def test_a_json_string_escaped_twice_is_masked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bearer = 'tok"en\\0123456789'
    _set(monkeypatch, BIFF_RELAY_TOKEN=bearer)
    twice = json.dumps(json.dumps(bearer))[1:-1]

    assert "0123456789" not in _said(f"saw {twice}")


def test_overlapping_secrets_are_masked_as_one_run_over_the_original_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Taking one out first left "[redacted]CCCC" of the second.
    _set(
        monkeypatch,
        BIFF_RELAY_TOKEN=_AAAABBBB,
        BIFF_RELAY_NKEYS_SEED="BBBBCCCC",
    )

    assert _said("saw AAAABBBBCCCC here") == "saw [redacted] here"


def test_a_secret_cut_at_the_end_of_a_string_is_masked_from_eight_characters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bearer = "abcdefghijklmnop"
    _set(monkeypatch, BIFF_RELAY_TOKEN=bearer)

    cut = _said("closed: abcdefghij")
    eight = _said("closed: abcdefgh")
    seven = _said("closed: abcdefg")

    assert (cut, eight, seven) == (
        "closed: [redacted]",
        "closed: [redacted]",
        _START_WITHHELD,
    )


_LONG_BEARER: Final = "abc/def+ghi-jkl"


def test_a_mixed_case_percent_encoding_is_masked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set(monkeypatch, BIFF_RELAY_TOKEN=_LONG_BEARER)

    assert _said("saw abc%2fdef%2Bghi-jkl") == "saw [redacted]"


def test_a_partial_percent_encoding_is_masked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set(monkeypatch, BIFF_RELAY_TOKEN=_LONG_BEARER)

    assert _said("saw abc%2Fdef+ghi-jkl and abc/def%2bghi%2Djkl") == (
        "saw [redacted] and [redacted]"
    )


_CUT: Final = "Tok3n/Secret99"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("r: Tok3n/Sec", "r: [redacted]"),  # after a delimiter
        ("xxTok3n/Sec", "xx[redacted]"),  # glued to the letters before it
        ("error:Tok3n/Secre", "error:[redacted]"),
        ("r: Tok3n%2FSec", "r: [redacted]"),  # partly percent-encoded, cut off
        ("r: Tok3n%2fSecr", "r: [redacted]"),  # lowercase hex
        ("r: Tok3n/S", _START_WITHHELD),  # seven, after a delimiter
        ("xxTok3n", "xxTok3n"),
    ],
)
def test_a_long_secrets_cut_tail_is_masked_from_eight_whatever_precedes_it(
    text: str, expected: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set(monkeypatch, BIFF_RELAY_TOKEN=_CUT)

    assert _said(text) == expected


def test_a_medium_secret_is_not_masked_by_the_cut_rule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set(monkeypatch, BIFF_RELAY_TOKEN=_WEAK_PHRASE)

    assert _said("xxpas and Tok3n/Sec") == "xxpas and Tok3n/Sec"


def test_the_cut_start_of_a_short_secret_at_the_end_withholds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set(monkeypatch, BIFF_RELAY_TOKEN=_WEAK_PHRASE)

    said = _said("refused: pas")

    assert ("withheld" in said, "BIFF_RELAY_TOKEN" in said, "pas" in said) == (
        True,
        True,
        False,
    )


def test_an_unparseable_relay_url_withholds_every_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set(monkeypatch, BIFF_RELAY_URL="tls://kai:hunter2hunter2@[h")

    said = _said("cannot reach tls://kai:hunter2hunter2@[h")

    assert (
        "hunter2" in said,
        "withheld" in said,
        "BIFF_RELAY_URL" in said,
    ) == (False, True, True)


_THIRTY_TWO: Final = "Zq8vKd3mWx9RtYp2LhNc7BsFj4GaUe6X"


@pytest.mark.parametrize(
    ("text", "outcome"),
    [
        ("r: Zq8", "same"),  # three characters: ordinary text
        ("xxZq8", "same"),
        ("r: Zq8v", "withheld"),  # four, after a delimiter
        ("xxZq8v", "same"),  # four, glued to letters: part of a longer word
        ("r: Zq8vKd3", "withheld"),  # seven
        ("xxZq8vKd3", "same"),
        ("r: Zq8vKd3m", "masked"),  # eight and more stay masked
        ("xxZq8vKd3m", "masked"),
        ("connection refused by the host", "same"),
        ("relay said: no route", "same"),
    ],
)
def test_text_ending_in_the_start_of_a_long_secret_withholds_from_four_to_seven(
    text: str, outcome: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set(monkeypatch, BIFF_RELAY_TOKEN=_THIRTY_TWO)

    said = _said(text)

    assert {
        "same": said == text,
        "withheld": "withheld" in said and "Zq8" not in said,
        "masked": "[redacted]" in said and "Zq8vKd3m" not in said,
    }[outcome]


def test_an_unparseable_relay_url_is_named_and_not_quoted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set(monkeypatch, BIFF_RELAY_URL="tls://kai:hunter2hunter2@[h")

    said = _said("daemon: protocol mismatch, stop the daemon")

    assert ("BIFF_RELAY_URL" in said, "fix" in said, "hunter2" in said) == (
        True,
        True,
        False,
    )
