"""A hello that fails in biffd says what kind of failure, never what it read."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Final

import pytest
from websockets import client as ws_client

from biff.client.errors import DaemonError
from tests.test_daemon.conftest import FakeResolver

if TYPE_CHECKING:
    from biff.daemon.operations.relays import ResolvedSession
    from biff.wire.frame_client import Hello
    from tests.test_daemon.conftest import Harness

_Q: Final = "QZXJ7WKVPM9R"
_FAILURES: Final = [
    KeyError(_Q.lower()),
    ValueError(f"invalid literal for int() with base 10: '{_Q}'"),
    AttributeError(f"'str' object has no attribute '{_Q}'"),
    TypeError(f"unhashable type: '{_Q}'"),
    RuntimeError(_Q),
]


def _windows() -> list[str]:
    return [f[i : i + 3] for f in (_Q, _Q.lower()) for i in range(len(_Q) - 2)]


async def _heard(
    harness: Harness,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    failure: Exception,
) -> str:
    """Return what a failed hello says to the client and to biff's own log."""

    async def raising(self: FakeResolver, hello: Hello) -> ResolvedSession:
        del self, hello
        raise failure

    monkeypatch.setattr(FakeResolver, "resolve", raising)

    with caplog.at_level(logging.DEBUG), pytest.raises(DaemonError) as refused:
        await harness.connect("s-secret", "kai")

    # Only biff's own records are the surface under test.  The websockets
    # library logs its random handshake key at DEBUG, and three characters of a
    # test secret turn up in 24 random base64 characters now and then.
    ours = [r for r in caplog.records if r.name.split(".")[0] == "biff"]
    return "\n".join(
        [str(refused.value)] + [f"{r.getMessage()}\n{r.exc_text or ''}" for r in ours]
    )


@pytest.mark.parametrize("failure", _FAILURES, ids=lambda e: type(e).__name__)
async def test_a_failure_in_the_hello_reaches_neither_the_reply_nor_the_log_by_text(
    failure: Exception,
    harness: Harness,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    heard = await _heard(harness, monkeypatch, caplog, failure)

    assert ([w for w in _windows() if w in heard], type(failure).__name__ in heard) == (
        [],
        True,
    )


async def test_a_random_handshake_key_that_holds_the_secret_is_not_a_leak(
    harness: Harness,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The flake: a 16-byte handshake key whose base64 holds secret text, by chance."""
    monkeypatch.setattr(ws_client, "generate_key", lambda: "QZXJ7WKVPM9RQZXJ7WKVPM==")

    heard = await _heard(harness, monkeypatch, caplog, TypeError(f"x '{_Q}'"))

    assert [w for w in _windows() if w in heard] == []
