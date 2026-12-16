"""RequestAnswerer: the failure reply, and how a refusal is logged."""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

from biff.daemon.operations.request_answerer import RequestAnswerer
from biff.wire.frame_reply import ErrorCode, Reply, ReplyError

if TYPE_CHECKING:
    import pytest

    from biff.daemon.operations.attachment import Attachment


def _attachment() -> Attachment:
    session = SimpleNamespace(session_id="s-kai")
    return cast("Attachment", SimpleNamespace(session=session))


def test_failure_carries_the_request_id_and_the_code() -> None:
    reply = RequestAnswerer.failure(7, ErrorCode.INTERNAL, "it broke")
    assert reply == Reply(
        id=7, error=ReplyError(code=ErrorCode.INTERNAL, message="it broke")
    )


def test_a_refusal_is_logged_whole_with_the_session(
    caplog: pytest.LogCaptureFixture,
) -> None:
    refused = RequestAnswerer.failure(7, ErrorCode.SESSION_REPLACED, "replaced")
    with caplog.at_level(
        logging.WARNING, logger="biff.daemon.operations.request_answerer"
    ):
        RequestAnswerer.log_refusal(_attachment(), "read", refused)
    [record] = caplog.records
    message = record.getMessage()
    assert "read" in message
    assert "s-kai" in message
    assert ErrorCode.SESSION_REPLACED.value in message
    assert "replaced" in message


def test_a_reply_that_is_not_a_refusal_logs_nothing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(
        logging.WARNING, logger="biff.daemon.operations.request_answerer"
    ):
        RequestAnswerer.log_refusal(_attachment(), "read", Reply(id=1, result=None))
    assert caplog.records == []
