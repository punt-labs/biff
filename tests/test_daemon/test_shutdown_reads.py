"""A daemon that stops hands the mail it holds back to the relay."""

from __future__ import annotations

import asyncio
import contextlib
import shutil
from typing import TYPE_CHECKING, cast

from biff.client.connection import DaemonClient
from biff.client.identity import ClientIdentity
from biff.daemon.operations.handback import Handback
from biff.daemon.stores.server import BiffDaemon
from biff.wire.run_dir import RunDir
from tests.test_daemon.claude_seats import until
from tests.test_daemon.conftest import CountingFactory, FakeResolver
from tests.test_daemon.consuming import ConsumingRelay

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

    from biff.wire.models import Message
    from tests.test_daemon.conftest import Harness

_WAIT = 3.0


class FetchingRelay(ConsumingRelay):
    """A consuming relay whose broadcast fetch says it took the mail, then stalls."""

    consumed = asyncio.Event()
    delay = 0.3

    async def fetch_user_inbox(self, user: str) -> list[Message]:
        unread = await super().fetch_user_inbox(user)
        type(self).consumed.set()
        await asyncio.sleep(type(self).delay)
        return unread


class FlakyRelay(ConsumingRelay):
    """A consuming relay whose next ``deliver`` calls can be made to fail."""

    failing = 0

    async def deliver(
        self,
        message: Message,
        *,
        sender_key: str = "",
        target_repo: str | None = None,
    ) -> None:
        if type(self).failing:
            type(self).failing -= 1
            msg = "the relay refused the publish"
            raise OSError(msg)
        await super().deliver(message, sender_key=sender_key, target_repo=target_repo)


class StalledPublishRelay(ConsumingRelay):
    """A consuming relay whose publishes can be made to never return."""

    stalled = False

    async def deliver(
        self,
        message: Message,
        *,
        sender_key: str = "",
        target_repo: str | None = None,
    ) -> None:
        if type(self).stalled:
            await asyncio.Event().wait()  # never; the caller's deadline cancels it
        await super().deliver(message, sender_key=sender_key, target_repo=target_repo)


class StuckRelay(ConsumingRelay):
    """A consuming relay whose broadcast fetch can hang before it takes any mail."""

    stuck = asyncio.Event()
    release = asyncio.Event()
    hanging = False

    async def fetch_user_inbox(self, user: str) -> list[Message]:
        if type(self).hanging:
            type(self).stuck.set()
            await type(self).release.wait()
        return await super().fetch_user_inbox(user)


class BroadcastStuckRelay(ConsumingRelay):
    """A consuming relay whose broadcast fetch hangs once the session fetch is done."""

    stuck = asyncio.Event()
    release = asyncio.Event()

    async def fetch_user_inbox(self, user: str) -> list[Message]:
        type(self).stuck.set()
        await type(self).release.wait()
        return await super().fetch_user_inbox(user)


class PacedRelay(ConsumingRelay):
    """A consuming relay with slow publishes and a broadcast fetch that can pause."""

    pace = 0.0
    publishing = asyncio.Event()
    hold_fetch = False
    fetched = asyncio.Event()
    release = asyncio.Event()

    async def deliver(
        self,
        message: Message,
        *,
        sender_key: str = "",
        target_repo: str | None = None,
    ) -> None:
        type(self).publishing.set()
        await asyncio.sleep(type(self).pace)
        await super().deliver(message, sender_key=sender_key, target_repo=target_repo)

    async def fetch_user_inbox(self, user: str) -> list[Message]:
        unread = await super().fetch_user_inbox(user)  # the relay gave the mail up
        if type(self).hold_fetch:
            type(self).fetched.set()
            await type(self).release.wait()
        return unread


class BarrierRelay(ConsumingRelay):
    """A relay whose publish pauses once the copy is in it, and whose fetch waits."""

    hold = False
    fetching = asyncio.Event()
    published = asyncio.Event()
    resume = asyncio.Event()

    async def deliver(
        self,
        message: Message,
        *,
        sender_key: str = "",
        target_repo: str | None = None,
    ) -> None:
        await super().deliver(message, sender_key=sender_key, target_repo=target_repo)
        if type(self).hold:
            type(self).published.set()  # the copy is in the relay...
            await type(self).resume.wait()  # ...and this call has not returned

    async def fetch_user_inbox(self, user: str) -> list[Message]:
        if type(self).hold:
            type(self).fetching.set()
            await type(self).published.wait()  # take mail only once the copy is there
        return await super().fetch_user_inbox(user)


def _bodies(result: object) -> list[str]:
    rows = cast("list[dict[str, str]]", cast("dict[str, object]", result)["data"])
    return [row["body"] for row in rows]


async def _read_after_restart(harness: Harness, tmp_path: Path) -> list[str]:
    """Return what kai reads from a new daemon over the relays the old one used."""
    # A restarted biffd keeps the key that identifies its relays.
    restarted_dir = tmp_path / "run-restarted"
    restarted_dir.mkdir(mode=0o700, exist_ok=True)
    key = harness.run_dir.path / "relay-seed.key"
    if key.exists():
        shutil.copy2(key, restarted_dir / "relay-seed.key")
    factory = CountingFactory()
    factory.relay_type = ConsumingRelay
    run_dir = RunDir(tmp_path / "run-restarted")
    restarted = BiffDaemon(
        run_dir=run_dir,
        port=0,
        sessions=harness.sessions,
        relays=BiffDaemon.Relays(
            resolver=FakeResolver(harness.relays_dir), relay_factory=factory
        ),
        timings=BiffDaemon.Timings(request_timeout=0.5),
    )
    await restarted.start()
    try:
        client = await DaemonClient.connect(
            run_dir=run_dir,
            port=restarted.port,
            identity=ClientIdentity(
                client="cli", session_id="s-kai", cwd="/work/repo", user="kai"
            ),
        )
        try:
            return sorted(_bodies(await client.request("read")))
        finally:
            await client.close()
    finally:
        await restarted.stop()


async def test_mail_a_read_took_while_the_daemon_stopped_is_there_after_a_restart(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(FetchingRelay, "consumed", asyncio.Event())
    harness.factory.relay_type = FetchingRelay
    kai = await harness.connect("s-kai", "kai")
    eric = await harness.connect("s-eric", "eric")
    await eric.request("write", to="kai", message="do not lose me")
    reading = asyncio.create_task(kai.request("read"))
    await asyncio.wait_for(FetchingRelay.consumed.wait(), _WAIT)

    await harness.daemon.stop()  # the relay has given the mail up; nothing replied yet

    await asyncio.gather(reading, return_exceptions=True)
    assert await _read_after_restart(harness, tmp_path) == ["do not lose me"]


async def test_one_held_message_the_relay_refuses_does_not_drop_the_others(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    harness.factory.relay_type = FlakyRelay
    kai = await harness.connect("s-kai", "kai")
    eric = await harness.connect("s-eric", "eric")
    for body in ("m1", "m2", "m3"):
        await eric.request("write", to="kai", message=body)
    await kai.request_held("read")  # all three are held, none confirmed
    monkeypatch.setattr(FlakyRelay, "failing", 1)  # the first publish at stop fails

    await harness.daemon.stop()  # m1 is refused: it is spilled, m2 and m3 filed

    assert await _read_after_restart(harness, tmp_path) == ["m1", "m2", "m3"]


async def test_a_read_that_never_finishes_does_not_hold_the_stop_or_the_held_mail(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(StuckRelay, "stuck", asyncio.Event())
    monkeypatch.setattr(StuckRelay, "release", asyncio.Event())
    monkeypatch.setattr(Handback, "SETTLE_SECONDS", 0.1)
    monkeypatch.setattr(Handback, "LOCK_SECONDS", 0.05)
    harness.factory.relay_type = StuckRelay
    kai = await harness.connect("s-kai", "kai")
    eric = await harness.connect("s-eric", "eric")
    await eric.request("write", to="kai", message="m1")
    await kai.request_held("read")  # m1 is held, unconfirmed
    await eric.request("write", to="kai", message="m2")
    monkeypatch.setattr(StuckRelay, "hanging", True)
    reading = asyncio.create_task(kai.request("read"))
    await asyncio.wait_for(StuckRelay.stuck.wait(), _WAIT)  # hangs before taking m2

    try:
        async with asyncio.timeout(0.4):  # the daemon's own wait is 0.5 s
            await harness.daemon.stop()
        # The stopped daemon's process is gone, so its read takes nothing more:
        # m1 was held and is filed back; m2 was never taken and is still there.
        assert await _read_after_restart(harness, tmp_path) == ["m1", "m2"]
    finally:
        StuckRelay.release.set()  # end the leftover read so the test leaves none
        await asyncio.gather(reading, return_exceptions=True)


async def test_session_mail_a_read_took_before_a_stuck_broadcast_fetch_survives_a_stop(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(BroadcastStuckRelay, "stuck", asyncio.Event())
    monkeypatch.setattr(BroadcastStuckRelay, "release", asyncio.Event())
    monkeypatch.setattr(Handback, "SETTLE_SECONDS", 0.1)
    harness.factory.relay_type = BroadcastStuckRelay
    kai = await harness.connect("s-kai", "kai")
    tty = cast("dict[str, dict[str, str]]", await kai.request("status"))["data"][
        "tty_name"
    ]
    eric = await harness.connect("s-eric", "eric")
    await eric.request("write", to=f"kai:{tty}", message="for this session")
    reading = asyncio.create_task(kai.request("read"))
    # The session fetch took the mail; the broadcast fetch has not returned.
    await asyncio.wait_for(BroadcastStuckRelay.stuck.wait(), _WAIT)
    try:
        await harness.daemon.stop()  # the wait for the read runs out
        assert await _read_after_restart(harness, tmp_path) == ["for this session"]
    finally:
        BroadcastStuckRelay.release.set()
        await asyncio.gather(reading, return_exceptions=True)


async def test_slow_publishes_at_stop_end_at_a_total_budget_and_are_logged(
    harness: Harness,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(Handback, "REFILE_SECONDS", 0.1)
    harness.factory.relay_type = StalledPublishRelay
    kai = await harness.connect("s-kai", "kai")
    eric = await harness.connect("s-eric", "eric")
    for body in ("m1", "m2", "m3"):
        await eric.request("write", to="kai", message=body)
    await kai.request_held("read")  # all three are held, none confirmed
    monkeypatch.setattr(StalledPublishRelay, "stalled", True)

    async with asyncio.timeout(0.4):  # the first publish would never end
        await harness.daemon.stop()

    assert "3 held messages were not given back" in caplog.text


async def test_mail_the_budget_left_unfiled_is_filed_back_at_the_next_start(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(Handback, "REFILE_SECONDS", 0.2)
    harness.factory.relay_type = PacedRelay
    kai = await harness.connect("s-kai", "kai")
    eric = await harness.connect("s-eric", "eric")
    for body in ("m1", "m2", "m3"):
        await eric.request("write", to="kai", message=body)
    await kai.request_held("read")  # all three are held, none confirmed
    monkeypatch.setattr(PacedRelay, "pace", 0.15)  # the budget ends in the second

    await harness.daemon.stop()

    assert await _read_after_restart(harness, tmp_path) == ["m1", "m2", "m3"]


async def test_a_fetch_that_finishes_after_the_seal_is_not_lost(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(Handback, "SETTLE_SECONDS", 0.05)
    monkeypatch.setattr(Handback, "LOCK_SECONDS", 3.0)
    monkeypatch.setattr(PacedRelay, "fetched", asyncio.Event())
    monkeypatch.setattr(PacedRelay, "release", asyncio.Event())
    harness.factory.relay_type = PacedRelay
    kai = await harness.connect("s-kai", "kai")
    eric = await harness.connect("s-eric", "eric")
    await eric.request("write", to="kai", message="m1")
    await kai.request_held("read")  # m1 is held, unconfirmed
    await eric.request("write", to="kai", message="m2")
    monkeypatch.setattr(PacedRelay, "hold_fetch", True)
    reading = asyncio.create_task(kai.request("read"))
    await asyncio.wait_for(PacedRelay.fetched.wait(), _WAIT)  # m2 is in flight

    stopping = asyncio.create_task(harness.daemon.stop())
    sessions = harness.daemon._core.sessions  # pyright: ignore[reportPrivateUsage]
    await until(lambda: sessions._sink is not None)  # pyright: ignore[reportPrivateUsage]
    PacedRelay.release.set()  # the fetch ends after the outboxes were sealed
    await asyncio.wait_for(stopping, _WAIT)

    await asyncio.gather(reading, return_exceptions=True)
    assert await _read_after_restart(harness, tmp_path) == ["m1", "m2"]


async def test_a_late_read_cannot_take_the_refiled_copy_of_a_held_message(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(Handback, "SETTLE_SECONDS", 0.05)
    monkeypatch.setattr(Handback, "LOCK_SECONDS", 0.1, raising=False)
    monkeypatch.setattr(BarrierRelay, "fetching", asyncio.Event())
    monkeypatch.setattr(BarrierRelay, "published", asyncio.Event())
    monkeypatch.setattr(BarrierRelay, "resume", asyncio.Event())
    harness.factory.relay_type = BarrierRelay
    kai = await harness.connect("s-kai", "kai")
    eric = await harness.connect("s-eric", "eric")
    await eric.request("write", to="kai", message="m1")
    await kai.request_held("read")  # m1 is held, unconfirmed
    monkeypatch.setattr(BarrierRelay, "hold", True)
    reading = asyncio.create_task(kai.request("read"))
    await asyncio.wait_for(BarrierRelay.fetching.wait(), _WAIT)

    stopping = asyncio.create_task(harness.daemon.stop())
    with contextlib.suppress(TimeoutError):  # it never is, once the hand-back waits
        await asyncio.wait_for(BarrierRelay.published.wait(), 0.5)
    BarrierRelay.resume.set()
    await asyncio.wait_for(stopping, _WAIT)

    try:
        assert await _read_after_restart(harness, tmp_path) == ["m1"]
    finally:
        BarrierRelay.published.set()  # let the read end
        await asyncio.gather(reading, return_exceptions=True)


async def test_held_mail_is_in_the_spill_file_before_the_hand_back_files_any_of_it(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A stop killed at launchd's 20 s must find the mail on disk: the spill is the
    # durable copy first, and what is filed is removed from it after.
    monkeypatch.setattr(Handback, "SETTLE_SECONDS", 0.05)
    monkeypatch.setattr(Handback, "REFILE_SECONDS", 30.0)
    monkeypatch.setattr(PacedRelay, "publishing", asyncio.Event())
    harness.factory.relay_type = PacedRelay
    kai = await harness.connect("s-kai", "kai")
    eric = await harness.connect("s-eric", "eric")
    await eric.request("write", to="kai", message="m1")
    await kai.request_held("read")  # m1 is held, unconfirmed
    monkeypatch.setattr(PacedRelay, "pace", 60.0)  # the publish never ends
    PacedRelay.publishing.clear()  # the writes above published too

    stopping = asyncio.create_task(harness.daemon.stop())
    await asyncio.wait_for(PacedRelay.publishing.wait(), _WAIT)  # filing has begun
    spill = harness.sessions.root.parent / "handback-spill.json"
    try:
        assert spill.exists()
        assert '"m1"' in spill.read_text()
    finally:  # the process is "killed" here
        stopping.cancel()
        await asyncio.gather(stopping, return_exceptions=True)


async def test_a_listener_that_never_closes_does_not_hold_back_the_hand_back(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def never(_self: object) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr("biff.daemon.rest.listener.Listener.wait_closed", never)
    monkeypatch.setattr(Handback, "CLOSE_SECONDS", 0.1, raising=False)
    harness.factory.relay_type = ConsumingRelay
    kai = await harness.connect("s-kai", "kai")
    eric = await harness.connect("s-eric", "eric")
    await eric.request("write", to="kai", message="m1")
    await kai.request_held("read")  # m1 is held

    async with asyncio.timeout(_WAIT):
        await harness.daemon.stop()

    assert await _read_after_restart(harness, tmp_path) == ["m1"]
