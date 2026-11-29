"""A hello that fails in biffd says what kind of failure, never what it read."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Final

import pytest

from biff.client.connection import DaemonError
from tests.test_daemon.conftest import FakeResolver

if TYPE_CHECKING:
    from biff.daemon.relays import ResolvedSession
    from biff.frame_client import Hello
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


@pytest.mark.parametrize("failure", _FAILURES, ids=lambda e: type(e).__name__)
async def test_a_failure_in_the_hello_reaches_neither_the_reply_nor_the_log_by_text(
    failure: Exception,
    harness: Harness,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def raising(self: FakeResolver, hello: Hello) -> ResolvedSession:
        del self, hello
        raise failure

    monkeypatch.setattr(FakeResolver, "resolve", raising)

    with caplog.at_level(logging.DEBUG), pytest.raises(DaemonError) as refused:
        await harness.connect("s-secret", "kai")

    heard = "\n".join(
        [str(refused.value)]
        + [f"{r.getMessage()}\n{r.exc_text or ''}" for r in caplog.records]
    )
    assert ([w for w in _windows() if w in heard], type(failure).__name__ in heard) == (
        [],
        True,
    )
