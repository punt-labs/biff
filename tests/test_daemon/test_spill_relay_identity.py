"""What a spill records as its relay tells relays apart; it is not a display text."""

from __future__ import annotations

import pytest

from biff.daemon.spill_entry import Spilled


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("relay-a:4222", "relay-b:4222"),  # two schemeless URLs
        ("relay-a.example:4222", "tls://relay-a.example:4222"),  # same host
        ("QZXJ7WKVPM9R", "ABCDEFGH1234"),  # two secrets in the url key
    ],
)
def test_two_different_relay_urls_never_share_an_identity(a: str, b: str) -> None:
    assert Spilled.relay_id(a, "repo") != Spilled.relay_id(b, "repo")


@pytest.mark.parametrize(
    ("url", "recorded"),
    [
        ("tls://relay.example:4222", "relay.example:4222|repo"),
        ("nats://user:pw@relay.example", "relay.example|repo"),
        ("tls://h1.example:4222,tls://h2.example:5222", "h1.example:4222|repo"),
        (None, "local|repo"),
    ],
)
def test_the_identity_of_a_url_with_a_scheme_is_what_old_spill_files_hold(
    url: str | None, recorded: str
) -> None:
    assert Spilled.relay_id(url, "repo") == recorded


def test_an_old_spill_file_still_matches_the_relay_it_came_from() -> None:
    old = (
        '{"session_id": "s", "agent": true, "cwd": "/w", "user": "kai", '
        '"session_key": "kai:s", "relay": "relay.example:4222|repo", "held": []}'
    )

    entry = Spilled.model_validate_json(old)

    assert entry.relay == Spilled.relay_id("tls://relay.example:4222", "repo")
