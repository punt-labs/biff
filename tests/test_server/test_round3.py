"""Round-3 hardening: canary scope, reaper input, restart policy, mailboxes."""

from __future__ import annotations

import logging
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

from biff.models import Message
from biff.relay import LocalRelay

if TYPE_CHECKING:
    import pytest


class TestMailboxesKeepWhatTheyCannotParse:
    async def test_marking_read_keeps_an_unparseable_line(self, tmp_path: Path) -> None:
        relay = LocalRelay(tmp_path)
        message = Message(from_user="eric", to_user="kai", body="hi")
        await relay.deliver(message)
        mailbox = tmp_path / "userinbox-kai.jsonl"
        mailbox.write_text(mailbox.read_text() + '{"from a newer biff": true}\n')
        await relay.mark_read_user_inbox("kai", [message.id])
        text = mailbox.read_text()
        assert '{"from a newer biff": true}' in text
        assert not await relay.fetch_user_inbox("kai")  # the message is read

    async def test_an_unparseable_line_is_warned_about_once(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        relay = LocalRelay(tmp_path)
        await relay.deliver(Message(from_user="eric", to_user="kai", body="hi"))
        mailbox = tmp_path / "userinbox-kai.jsonl"
        junk = f"{{not json {uuid.uuid4()}\n"
        mailbox.write_text(mailbox.read_text() + junk)
        with caplog.at_level(logging.ERROR, logger="biff.mailbox_line"):
            for _ in range(5):
                await relay.fetch_user_inbox("kai")
        failed = [r for r in caplog.records if "fails validation" in r.getMessage()]
        assert len(failed) == 1
