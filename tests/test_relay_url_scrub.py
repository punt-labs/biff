"""A relay URL with no scheme is never shown: it may be a secret in the wrong key."""

from __future__ import annotations

from typing import Final

import pytest
from nats.aio.client import Client as NatsClient

from biff.models import RelayConnectError
from biff.nats_connection import Scrub
from biff.nats_relay import NatsRelay

_Q: Final = "QZXJ7WKVPM9R"


@pytest.mark.parametrize(
    "url",
    [_Q, _Q.lower(), f"{_Q}:4222", f"user:{_Q}@", f"{_Q},other", "//" + _Q],
)
def test_a_url_without_a_scheme_is_an_unknown_host(url: str) -> None:
    assert Scrub.relay_url(url) == "<unknown host>"


@pytest.mark.parametrize(
    ("url", "shown"),
    [
        ("tls://relay.example:4222", "relay.example:4222"),
        ("nats://user:pw@relay.example", "relay.example"),
        ("tls://h1.example:4222,tls://h2.example:5222", "h1.example:4222"),
    ],
)
def test_a_url_with_a_scheme_still_shows_its_host(url: str, shown: str) -> None:
    assert Scrub.relay_url(url) == shown


async def test_a_failed_dial_names_no_part_of_a_schemeless_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def refuse(self: NatsClient, *args: object, **kwargs: object) -> None:
        del self, args, kwargs
        raise ConnectionRefusedError

    monkeypatch.setattr(NatsClient, "connect", refuse)
    relay = NatsRelay(url=_Q)

    with pytest.raises(RelayConnectError) as refused:
        await relay.get_unread_summary("kai:abc")

    said = str(refused.value).lower()
    assert [w for w in (_Q.lower()[i : i + 3] for i in range(10)) if w in said] == []
