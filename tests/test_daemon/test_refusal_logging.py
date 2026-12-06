"""biffd's own log holds the reason for every refusal it replies with."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

import pytest

from biff.client.connection import DaemonError
from biff.daemon.refusal import RefusalError
from biff.daemon.relays import RelayPool
from biff.frame_reply import ErrorCode
from biff.relay import LocalRelay

if TYPE_CHECKING:
    from pathlib import Path

    from tests.test_daemon.conftest import Harness


async def test_a_refusal_reply_is_logged_with_code_method_session_and_message(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    client = await harness.connect("s-kai", "kai")

    with (
        caplog.at_level(logging.WARNING, logger="biff.daemon"),
        pytest.raises(DaemonError),
    ):
        await client.request("no_such_method")

    warned = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any(
        "no_such_method" in m and "s-kai" in m and "unknown method" in m for m in warned
    ), warned


@pytest.mark.parametrize("harness", [0.2], indirect=True)
async def test_a_request_timeout_is_logged(
    harness: Harness,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = await harness.connect("s-kai", "kai")
    methods = harness.daemon._core.methods  # pyright: ignore[reportPrivateUsage]

    async def slow(*_args: object, **_kwargs: object) -> None:
        await asyncio.sleep(30)

    monkeypatch.setattr(type(methods), "call", slow)

    with (
        caplog.at_level(logging.WARNING, logger="biff.daemon"),
        pytest.raises(DaemonError),
    ):
        await client.request("status")

    warned = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("status" in m and "s-kai" in m and "timed out" in m for m in warned)


def test_the_closed_relays_refusal_says_what_to_do(tmp_path: Path) -> None:
    pool = RelayPool(lambda resolved: LocalRelay(resolved.data_dir))

    async def close_then_acquire() -> RefusalError:
        from biff.daemon.relays import ResolvedSession
        from biff.models import BiffConfig

        await pool.close()
        resolved = ResolvedSession(
            config=BiffConfig(user="kai", repo_name="test"),
            data_dir=tmp_path,
            repo_root=None,
        )
        with pytest.raises(RefusalError) as refused:
            pool.acquire(resolved)
        return refused.value

    refusal = asyncio.run(close_then_acquire())

    assert refusal.reply_error.code is ErrorCode.RELAY_CLOSED
    assert "run the command again" in refusal.reply_error.message
