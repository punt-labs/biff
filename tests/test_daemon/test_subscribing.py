"""ArrivalSubscriber: a replaced session is refused instead of subscribed."""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

from biff.daemon.operations.subscribing import ArrivalSubscriber
from biff.wire.frame_client import Subscribe
from biff.wire.frame_reply import ErrorCode

if TYPE_CHECKING:
    import pytest

    from biff.daemon.operations.attachment import Attachment
    from biff.daemon.operations.core import DaemonCore
    from biff.daemon.operations.wire import Wire


def test_a_replaced_session_is_refused_and_the_refusal_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    attachment = cast(
        "Attachment",
        SimpleNamespace(is_current=False, session=SimpleNamespace(session_id="s-kai")),
    )
    subscriber = ArrivalSubscriber(
        cast("Wire", object()), attachment, cast("DaemonCore", object())
    )
    with caplog.at_level(
        logging.WARNING, logger="biff.daemon.operations.request_answerer"
    ):
        reply = subscriber.start(Subscribe(id=4))
    assert reply.id == 4
    assert reply.error is not None
    assert reply.error.code is ErrorCode.SESSION_REPLACED
    assert any("s-kai" in r.getMessage() for r in caplog.records)
