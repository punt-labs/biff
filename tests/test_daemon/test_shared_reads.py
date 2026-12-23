"""Exercise the local relay's pending read window independently of transport."""

from __future__ import annotations

import pytest

from biff.daemon.domain import shared_reads
from biff.daemon.domain.shared_reads import SharedReads
from biff.wire.models import Message


async def test_failed_mark_releases_only_its_batch() -> None:
    inbox = SharedReads()
    first, second = object(), object()
    one, two = [Message(from_user="eric", to_user="kai", body=b) for b in ("a", "b")]
    direct = one.model_copy(update={"to_user": "kai:other"})

    async def fail() -> None:
        raise OSError

    mark = inbox.reserve(first, [one], fail, lambda: True)
    retry = inbox.reserve(first, [two], fail, lambda: True)
    assert inbox.available(first, [one, two]) == [one, two]
    assert inbox.available(second, [one, two, direct]) == [direct]
    with pytest.raises(OSError):
        await mark()
    assert inbox.available(second, [one, two]) == [one]
    with pytest.raises(OSError):
        await retry()
    assert inbox.available(second, [one, two]) == [one, two]


async def test_late_ack_does_not_release_a_new_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inbox = SharedReads()
    mail = [Message(from_user="eric", to_user="kai", body="shared")]
    first, second = object(), object()
    active = True

    async def mark() -> None:
        pass

    with monkeypatch.context() as patch:
        patch.setattr(shared_reads, "_MAX_HOLD", 0)
        late = inbox.reserve(first, mail, mark, lambda: True)
    assert inbox.available(second, mail) == mail
    current = inbox.reserve(second, mail, mark, lambda: active)
    await late()
    assert not inbox.available(first, mail)
    active = False
    assert inbox.available(first, mail) == mail
    await current()
