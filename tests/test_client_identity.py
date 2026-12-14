"""A client identity becomes the hello that names its session."""

from __future__ import annotations

from typing import TYPE_CHECKING

from biff.client.identity import ClientIdentity

if TYPE_CHECKING:
    import pytest


def test_the_hello_carries_the_caller_facts_and_the_mac(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("BIFF_RELAY_URL", raising=False)
    identity = ClientIdentity(client="cli", session_id="s-1", cwd="/work", user="kai")

    hello = identity.hello("a" * 64)

    assert (hello.client, hello.session_id, hello.cwd, hello.user) == (
        "cli",
        "s-1",
        "/work",
        "kai",
    )
    assert hello.mac == "a" * 64
