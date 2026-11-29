"""What a spill records as its relay tells relays apart; it is not a display text."""

from __future__ import annotations

import pytest

from biff.daemon.spill_entry import Spilled


@pytest.mark.parametrize("typed", ["x", "Tok3", "QZXJ7WKV", "Q" * 32])
def test_a_url_without_a_scheme_records_only_a_constant(typed: str) -> None:
    assert Spilled.relay_id(typed, "repo") == "no-scheme|repo"


def test_a_schemed_url_never_records_the_marker() -> None:
    ids = {Spilled.relay_id(u, "repo") for u in ("tls://relay.example", "nats://h:1")}
    assert all(not i.startswith("no-scheme") for i in ids)


def test_two_urls_with_a_scheme_and_different_hosts_differ() -> None:
    assert Spilled.relay_id("tls://a.example", "repo") != Spilled.relay_id(
        "tls://b.example", "repo"
    )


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


@pytest.mark.parametrize("url", ["tls://", "nats://:4222", "tls://[bad"])
def test_a_url_with_a_scheme_and_no_readable_host_is_never_replayable(url: str) -> None:
    assert Spilled.relay_id(url, "repo") == "no-scheme|repo"
