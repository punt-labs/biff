"""Tests for showing and comparing a configured relay URL."""

from __future__ import annotations

import pytest

from biff.wire.relay_url import RelayUrl


@pytest.mark.parametrize(
    ("raw", "shown"),
    [
        ("", ""),
        ("   ", ""),
        ("nats://Relay.Example:4222/path", "nats://relay.example:4222"),
        ("tls://user:secret@relay.example:4222", "tls://relay.example:4222"),
        ("no-scheme-here", "unparseable"),
        ("nats://host with space", "unparseable"),
        ("nats://a/b@evil.example", "unparseable"),
        ("1bad://relay.example", "unparseable"),
        ("nats://relay\x1b[31m.example", "unparseable"),
    ],
)
def test_display_never_shows_userinfo_or_odd_characters(raw: str, shown: str) -> None:
    assert RelayUrl(raw).display() == shown


@pytest.mark.parametrize(
    ("raw", "folded"),
    [
        ("NATS://Relay.Example:4222/", "nats://relay.example:4222"),
        ("nats://user@Relay.Example/x?y=1", "nats://user@relay.example/x?y=1"),
        ("  plain-text  ", "plain-text"),
    ],
)
def test_normalised_folds_scheme_and_host_and_drops_the_final_slash(
    raw: str, folded: str
) -> None:
    assert RelayUrl(raw).normalised() == folded


def test_repr_and_str_never_show_userinfo() -> None:
    url = RelayUrl("tls://user:secret@relay.example:4222")
    assert "secret" not in repr(url)
    assert "secret" not in str(url)
    assert repr(url) == "RelayUrl('tls://relay.example:4222')"
