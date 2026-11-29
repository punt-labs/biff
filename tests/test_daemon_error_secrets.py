"""A refusal from biffd never repeats a relay secret the client holds."""

from __future__ import annotations

import pytest

from biff.client.connection import DaemonError
from biff.frame_reply import ErrorCode

_TOKEN = "tok-client-0123456789"


@pytest.fixture(autouse=True)
def _client_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BIFF_RELAY_TOKEN", _TOKEN)
    monkeypatch.setenv("BIFF_RELAY_URL", "nats://kai:hunter2-pass@relay.example:4222")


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
    said: str, secret: str
) -> None:
    refused = DaemonError(ErrorCode.INTERNAL, said)

    assert (secret in str(refused), secret in refused.message) == (False, False)


def test_a_refusal_without_a_secret_is_unchanged() -> None:
    said = "this process's relay settings must equal biffd's: BIFF_RELAY_TOKEN"

    assert str(DaemonError(ErrorCode.BAD_HELLO, said)) == said
