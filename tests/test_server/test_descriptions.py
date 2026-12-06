"""Tests for dynamic tool description updates and inbox polling."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

import pytest

from biff.models import BiffConfig, Message, UnreadSummary
from biff.nats_relay import NatsRelay
from biff.plugins.claude_code.unread_file import MAX_UNREAD_COUNT, write_unread_file
from biff.relay import LocalRelay
from biff.server import handshake_delivery
from biff.server.app import create_server
from biff.server.display_queue import DisplayItem, DisplayQueue
from biff.server.process_session import PROCESS_SESSION
from biff.server.state import ServerState
from biff.server.talk_description import TalkDescription
from biff.server.tools import _descriptions
from biff.server.tools._descriptions import (
    SubscriptionBinding,
    _InboxPokeGate,
    _reconcile_inbox_notify_sub,
    _reconcile_talk_sub,
    _reconcile_wall_notify_sub,
    _Seen,
    _sync_unread_file,
    poll_inbox,
    refresh_read_messages,
    subscribe_inbox_notify,
    subscribe_talk,
    subscribe_wall_notify,
)
from biff.talk_latch import TalkNotifyLatch
from biff.talk_state import TalkState
from tests._state import create_state
from tests._trust_phrases import assert_no_trust_phrase

if TYPE_CHECKING:
    from fastmcp import FastMCP

_TEST_REPO = "_test-server"
_KAI_SESSION = "kai:tty1"
_TALK_LOGGER = "test.talk_latch"


def _test_latch() -> TalkNotifyLatch:
    """A fresh latch for reconcile tests that do not assert on its logs."""
    return TalkNotifyLatch.for_resubscribe(logging.getLogger(_TALK_LOGGER))


@pytest.fixture
def state(tmp_path: Path) -> ServerState:
    return create_state(
        BiffConfig(user="kai", repo_name=_TEST_REPO),
        tmp_path,
        tty="tty1",
        hostname="test-host",
        pwd="/test",
    )


class TestUnreadFile:
    """Verify unread.json is written for status bar consumption."""

    @pytest.fixture
    def state_with_path(self, tmp_path: Path) -> ServerState:
        return create_state(
            BiffConfig(user="kai", repo_name=_TEST_REPO),
            tmp_path,
            tty="tty1",
            hostname="test-host",
            pwd="/test",
            unread_path=tmp_path / "unread.json",
        )

    async def test_sync_drops_a_talk_item_whose_turn_is_over(
        self, state_with_path: ServerState
    ) -> None:
        """Display rotation is computed when the file is written, not by a tick.

        A talk item is shown for one turn and then discarded; nothing runs
        between events, so the next write of the status file is what notices.
        """
        clock = [0.0]
        queue = DisplayQueue(turn_duration=15.0, clock=lambda: clock[0])
        object.__setattr__(state_with_path, "display_queue", queue)
        queue.add(DisplayItem(kind="talk", text="eric: hi", source_key="talk:1"))
        clock[0] = 16.0

        await _sync_unread_file(state_with_path)

        assert state_with_path.unread_path is not None
        data = json.loads(state_with_path.unread_path.read_text())
        assert data["display_items"] == []

    async def test_get_session_failure_does_not_crash_caller(
        self, state_with_path: ServerState
    ) -> None:
        """Keep a successful primary result when the plan-field lookup fails.

        Only get_session fails; get_unread_summary succeeds to isolate the
        plan lookup from the independent unread-summary guard.
        """
        mcp = create_server(state_with_path)

        async def _always_fails(*_args: object, **_kwargs: object) -> None:
            msg = "nats: timeout"
            raise TimeoutError(msg)

        state_with_path.relay.get_session = _always_fails  # type: ignore[method-assign]
        await refresh_read_messages(mcp, state_with_path)  # must not raise
        assert state_with_path.unread_path is not None
        assert not state_with_path.unread_path.exists()  # write skipped, not crashed

    async def test_clamps_unread_count_at_max(self, tmp_path: Path) -> None:
        path = tmp_path / "unread.json"
        summary = UnreadSummary(count=999)
        write_unread_file(
            path,
            summary,
            repo_name=_TEST_REPO,
            user="kai",
            tty_name="tty1",
            biff_enabled=True,
        )
        data = json.loads(path.read_text())
        assert data["count"] == MAX_UNREAD_COUNT

    async def test_includes_this_processs_own_pid(self, tmp_path: Path) -> None:
        """``unread-nudge.sh`` uses ``server_pid`` to detect when a
        ``.json`` was written by a different server process than whichever
        process last updated its ``.nudged`` sidecar (PID reuse after an
        unclean kill, or a same-PID subprocess restart). The field must be this
        process's actual ``os.getpid()``,
        not a placeholder.
        """
        path = tmp_path / "unread.json"
        write_unread_file(
            path,
            UnreadSummary(count=1),
            repo_name=_TEST_REPO,
            user="kai",
            tty_name="tty1",
            biff_enabled=True,
        )
        data = json.loads(path.read_text())
        assert data["server_pid"] == os.getpid()

    async def test_no_write_when_path_is_none(self, state: ServerState) -> None:
        assert state.unread_path is None
        mcp = create_server(state)
        await state.relay.deliver(
            Message(from_user="eric", to_user=_KAI_SESSION, body="test")
        )
        await refresh_read_messages(mcp, state)
        # No error — function completes without attempting file write

    async def test_sync_without_summary_reports_own_count_and_identity(
        self, tmp_path: Path
    ) -> None:
        """``_sync_unread_file(state)`` with no ``summary=`` — the shape the
        display-queue rotation path calls it with — writes this session's
        own unread count under the agent's own identity.
        """
        state = create_state(
            BiffConfig(user="kai", repo_name=_TEST_REPO),
            tmp_path,
            tty="tty1",
            hostname="test-host",
            pwd="/test",
            unread_path=tmp_path / "unread.json",
        )
        await state.relay.deliver(
            Message(from_user="eric", to_user=_KAI_SESSION, body="for kai")
        )

        await _sync_unread_file(state)

        assert state.unread_path is not None
        data = json.loads(state.unread_path.read_text())
        assert (data["count"], data["user"]) == (1, "kai")


class TestTalkSignal:
    """``talk_signal`` keys on invite identity so same-count churn is detected."""

    def _talk(self, tmp_path: Path) -> TalkState:
        return TalkState(
            relay=LocalRelay(tmp_path), user="kai", tty="t", session_key="kai:t"
        )

    @staticmethod
    def _invite(from_key: str) -> dict[str, str]:
        return {
            "type": "invite",
            "from": "eric",
            "from_key": from_key,
            "to_key": "kai:t",
        }

    def test_same_count_session_churn_changes_signal(self, tmp_path: Path) -> None:
        """One inviter session superseded by another keeps the count but changes
        the signal, so the poller refreshes and never leaves a stale accept hint.
        """
        talk = self._talk(tmp_path)
        talk.receive(self._invite("eric:aaa"))
        talk.drain_for_agent()
        before = TalkDescription.signal(talk)
        talk.receive(self._invite("eric:bbb"))  # supersedes; count stays 1
        talk.drain_for_agent()
        after = TalkDescription.signal(talk)
        assert len(talk.pending_invites) == 1
        assert before != after


class TestTalkDescriptionAcceptHint:
    """The ``[TALK]`` marker names the inviter's session by its display tty.

    The accept hint must read as the ``user:ttyN`` address ``/who`` shows —
    the form ``talk user:ttyN`` resolves against — not the opaque session-key
    hex the inviter's session actually keys on.  Same source as
    ``format_agent_drain`` (``PendingInvite.accept_command``), so both surfaces
    stay reconciled.
    """

    def test_marker_renders_display_tty_not_key_hex(self, tmp_path: Path) -> None:
        talk = TalkState(
            relay=LocalRelay(tmp_path), user="kai", tty="t", session_key="kai:t"
        )
        talk.receive(
            {
                "type": "invite",
                "from": "jfreeman",
                "from_tty": "tty6",
                "from_key": "jfreeman:75abc665",
                "to_key": "kai:t",
            }
        )
        talk.drain_for_agent()  # records the pending invite

        desc = TalkDescription.of(talk)

        assert "talk jfreeman:tty6" in desc
        assert "75abc665" not in desc
        assert '"jfreeman" wants to talk' in desc
        assert "to accept." in desc
        assert_no_trust_phrase(desc)


class TestTalkDescriptionQueuedInvite:
    """A queued (undrained) invite reads as an invite, not a chat message.

    An unsolicited invite lands in the queue before ``talk_read`` moves it into
    ``pendingInvites``.  Rendering that queued frame as "N new message" would
    tell the agent to read a message when it should accept a talk; the marker
    must read "wants to talk" for a queued invite and "new message" only for a
    queued chat message.  Both light ``[TALK]``.
    """

    def _talk(self, tmp_path: Path) -> TalkState:
        return TalkState(
            relay=LocalRelay(tmp_path), user="kai", tty="t", session_key="kai:t"
        )

    def test_queued_invite_reads_as_invite(self, tmp_path: Path) -> None:
        talk = self._talk(tmp_path)
        talk.receive(
            {
                "type": "invite",
                "from": "eric",
                "from_tty": "tty2",
                "from_key": "eric:def67890",
                "to_key": "kai:t",
            }
        )  # left undrained — still in the queue, not yet in pendingInvites

        desc = TalkDescription.of(talk)

        assert "[TALK]" in desc
        assert '"eric" wants to talk' in desc
        assert "call talk_read to see it and the command that accepts it" in desc
        assert "talk to accept." not in desc
        assert_no_trust_phrase(desc)
        assert "new message" not in desc

    def test_queued_chat_message_reads_as_message(self, tmp_path: Path) -> None:
        talk = self._talk(tmp_path)
        talk.receive(
            {
                "type": "message",
                "from": "eric",
                "from_tty": "tty2",
                "from_key": "eric:def67890",
                "body": "hi",
                "to_key": "kai:t",
            }
        )

        desc = TalkDescription.of(talk)

        assert "[TALK]" in desc
        assert "1 new message" in desc
        assert "wants to talk" not in desc


class TestTalkDescriptionConnectedHint:
    """The connected ``[TALK]`` hint names the partner's session (DES-043).

    A bare ``talk user`` reply hint can fail resolution when the partner
    runs several sessions; the connected hint must carry the partner's tty so
    it reads as the session-scoped ``talk user:tty`` the accept path emits.
    """

    def test_connected_hint_carries_partner_tty(self, tmp_path: Path) -> None:
        talk = TalkState(
            relay=LocalRelay(tmp_path), user="kai", tty="t", session_key="kai:t"
        )
        talk.begin_connected(
            partner="jfreeman", partner_tty="tty6", partner_key="jfreeman:75abc665"
        )

        desc = TalkDescription.of(talk)

        assert "talk jfreeman:tty6" in desc
        assert "talk jfreeman <" not in desc

    def test_connected_hint_falls_back_to_bare_without_tty(
        self, tmp_path: Path
    ) -> None:
        talk = TalkState(
            relay=LocalRelay(tmp_path), user="kai", tty="t", session_key="kai:t"
        )
        talk.begin_connected(
            partner="jfreeman", partner_tty="", partner_key="jfreeman:75abc665"
        )

        desc = TalkDescription.of(talk)

        assert "talk jfreeman <message>" in desc


# The local relay's file watch delivers within a second or two on macOS
# (FSEvents batches a change to an existing file) and at once on Linux.
_WATCH_DEADLINE = 15.0


async def _until(check: Callable[[], bool]) -> None:
    """Wait up to ``_WATCH_DEADLINE`` for *check* to hold."""
    async with asyncio.timeout(_WATCH_DEADLINE):
        while not check():
            await asyncio.sleep(0.01)


class TestPollInbox:
    """Verify the background inbox poller detects changes and refreshes."""

    # Each test sleeps a fixed multiple of this interval, then asserts the
    # poller has completed a cycle (written unread.json, updated the tool
    # description). The poller is a real asyncio task competing for the event
    # loop, so the sleep must leave it enough wall-clock to be scheduled and
    # finish a cycle. At 0.01s a three-cycle wait is 30ms — too little on a
    # loaded machine (CI or a busy dev box), where the first write has not
    # landed when the assertion runs and the test fails deterministically,
    # not randomly. 0.05s gives every wait 5x the headroom while keeping the
    # suite fast. 0.05s cleared ordinary load but still missed the initial
    # write on a dev box spiking past ~60; 0.1s gives the first write ~300ms,
    # clearing realistic contention while the longest wait stays ~1.5s. CI
    # runs far below that load, so this is dev-box headroom, not a CI need.
    _FAST_INTERVAL = 0.1

    @pytest.fixture
    def state_with_path(self, tmp_path: Path) -> ServerState:
        return create_state(
            BiffConfig(user="kai", repo_name=_TEST_REPO),
            tmp_path,
            tty="tty1",
            hostname="test-host",
            pwd="/test",
            unread_path=tmp_path / "unread.json",
        )

    async def _run_poller(
        self,
        mcp: FastMCP[ServerState],
        state: ServerState,
        *,
        cycles: int = 5,
    ) -> None:
        """Run the poller for a few cycles then cancel it."""
        task = asyncio.create_task(poll_inbox(mcp, state))
        if state.unread_path is not None:
            path = state.unread_path
            await _until(path.exists)  # the first pass has run
        await asyncio.sleep(self._FAST_INTERVAL * cycles)
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

    async def test_cancellation_between_initial_subscribes_unsubscribes_talk(
        self, state_with_path: ServerState, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Clean up the talk subscription if the inbox subscription is cancelled.

        The teardown guard must cover both awaits so a cancellation between them
        cannot orphan an established subscription.
        """
        talk_unsubscribe = AsyncMock()
        talk_binding = SubscriptionBinding(MagicMock(unsubscribe=talk_unsubscribe), 0)

        async def _fake_subscribe_talk(
            state: ServerState,
            latch: TalkNotifyLatch,
            gate: _InboxPokeGate,
        ) -> SubscriptionBinding | None:
            del state, latch, gate
            return talk_binding

        inbox_subscribe_started = asyncio.Event()

        async def _hanging_subscribe_inbox_notify(
            state: ServerState,
            latch: TalkNotifyLatch,
            gate: _InboxPokeGate,
        ) -> SubscriptionBinding | None:
            del state, latch, gate
            inbox_subscribe_started.set()
            await asyncio.sleep(5.0)  # never resolves before the cancellation
            msg = "unreachable — cancellation must fire first"
            raise AssertionError(msg)

        monkeypatch.setattr(_descriptions, "subscribe_talk", _fake_subscribe_talk)
        monkeypatch.setattr(
            _descriptions, "subscribe_inbox_notify", _hanging_subscribe_inbox_notify
        )

        mcp = create_server(state_with_path)
        task = asyncio.create_task(poll_inbox(mcp, state_with_path))
        await inbox_subscribe_started.wait()
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

        talk_unsubscribe.assert_awaited_once()

    async def test_generation_bump_during_tick_reconciles_same_tick(
        self, state_with_path: ServerState, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A generation bump inside ``_safe_tick`` is rebound the SAME tick.

        The tick's relay calls are what trigger the wedge teardown that advances
        ``connection_generation``.  Reconciling AFTER the tick rebinds the SUB in
        the same iteration; reconciling before defers it a full poll interval —
        minutes of dead talk on the agent-facing MCP path.

        The tick sets the shutdown event, so the loop exits at the top of the
        NEXT iteration.  With the reconcile after the tick the re-subscribe to
        the bumped generation still runs before that exit; with the reconcile
        before the tick it never runs — the discriminating observation.
        """
        gen = [0]
        events: list[tuple[str, int]] = []
        shutdown = asyncio.Event()

        def _gen(_state: ServerState) -> int:
            return gen[0]

        async def fake_subscribe(
            _state: ServerState,
            _latch: TalkNotifyLatch,
            _gate: _InboxPokeGate,
        ) -> SubscriptionBinding:
            events.append(("subscribe", gen[0]))
            return SubscriptionBinding(AsyncMock(), gen[0])

        async def fake_tick(
            _mcp: FastMCP[ServerState],
            _state: ServerState,
            seen: _Seen,
            *,
            gate: _InboxPokeGate,
            due: bool = False,
        ) -> _Seen:
            del gate, due
            events.append(("tick", gen[0]))
            if gen[0] == 0:
                gen[0] = 1  # the tick's relay calls trigger _force_reconnect
                shutdown.set()  # stop after this iteration completes
            return seen

        monkeypatch.setattr(_descriptions, "subscribe_talk", fake_subscribe)
        monkeypatch.setattr(_descriptions, "_relay_generation", _gen)
        monkeypatch.setattr(_descriptions, "_safe_tick", fake_tick)

        mcp = create_server(state_with_path)
        await poll_inbox(mcp, state_with_path, shutdown=shutdown)

        assert ("subscribe", 1) in events  # rebound to the bumped generation
        # …and rebound before any further tick — same iteration as the bump.
        assert events == [("subscribe", 0), ("tick", 0), ("subscribe", 1)]

    async def test_cancellation_is_clean(self, state_with_path: ServerState) -> None:
        """Cancelling the poller task does not raise."""
        mcp = create_server(state_with_path)
        task = asyncio.create_task(poll_inbox(mcp, state_with_path))
        await asyncio.sleep(self._FAST_INTERVAL * 2)
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        assert task.done()

    async def test_establishes_and_tears_down_all_subs(self, tmp_path: Path) -> None:
        """Open the talk, inbox, wall and channel-check subscriptions together.

        Each subscription must be established at startup and unsubscribed on
        teardown, including subscriptions unavailable on the local relay.
        """
        nc = AsyncMock()
        talk_handle = AsyncMock()
        inbox_handle = AsyncMock()
        wall_handle = AsyncMock()
        check_handle = AsyncMock()

        async def fake_subscribe(subject: str, *, cb: object) -> AsyncMock:
            del cb
            if "talk" in subject:
                return talk_handle
            if "channel.check" in subject:
                return check_handle
            if "wallnotify" in subject:
                return wall_handle
            return inbox_handle

        nc.subscribe = AsyncMock(side_effect=fake_subscribe)

        relay = MagicMock(spec=NatsRelay)
        relay.get_nc = AsyncMock(return_value=nc)
        relay.connection_generation = 0
        relay.talk_notify_subject = MagicMock(return_value="biff.talk.notify.kai:tty1")
        relay.inbox_notify_subject = MagicMock(
            return_value="biff-dev._test-server.notify.kai"
        )
        relay.wall_notify_subject = MagicMock(
            return_value="biff-dev._test-server.wallnotify"
        )
        relay.channel_check_subject = MagicMock(
            return_value="biff-dev.channel.check.kai:tty1"
        )
        relay.get_wall = AsyncMock(return_value=None)
        relay.get_unread_summary = AsyncMock(return_value=UnreadSummary(count=0))

        state = create_state(
            BiffConfig(user="kai", repo_name=_TEST_REPO),
            tmp_path,
            tty="tty1",
            hostname="test-host",
            pwd="/test",
            relay=relay,
        )
        mcp = create_server(state)
        task = asyncio.create_task(poll_inbox(mcp, state))
        await asyncio.sleep(self._FAST_INTERVAL * 3)
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

        subjects = [c.args[0] for c in nc.subscribe.call_args_list]
        assert any("talk" in s for s in subjects)
        assert any(s.endswith("notify.kai") and "talk" not in s for s in subjects)
        assert any(s.endswith("wallnotify") for s in subjects)
        assert any("channel.check" in s for s in subjects)
        talk_handle.unsubscribe.assert_awaited_once()
        check_handle.unsubscribe.assert_awaited_once()
        inbox_handle.unsubscribe.assert_awaited_once()
        wall_handle.unsubscribe.assert_awaited_once()

    async def test_liveness_wait_recovers_from_a_client_discard(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A client discard must not strand every always-on SUB forever.

        Waiting on the wake event alone with no timeout has a real
        liveness hole: a wedge teardown (``_force_reconnect``) or give-up
        close (``_on_closed``) orphans every SUB on the dead client, and
        only the reconcile step — which runs after ``_sleep_or_wake``
        returns — can rebind them. With no live SUB, no poke can ever
        arrive to end that wait, so reconcile never runs and the SUBs
        stay stranded permanently. ``_SUB_RECONCILE_INTERVAL`` (shrunk here
        for test speed) is the liveness check that breaks this: it bounds
        the wait, so reconcile still gets scheduled with zero poke traffic.
        """
        monkeypatch.setattr(
            _descriptions, "_SUB_RECONCILE_INTERVAL", self._FAST_INTERVAL
        )
        nc = AsyncMock()
        subscribe_calls = 0

        async def fake_subscribe(subject: str, *, cb: object) -> AsyncMock:
            del subject, cb
            nonlocal subscribe_calls
            subscribe_calls += 1
            return AsyncMock()

        nc.subscribe = AsyncMock(side_effect=fake_subscribe)

        relay = MagicMock(spec=NatsRelay)
        relay.get_nc = AsyncMock(return_value=nc)
        relay.connection_generation = 0
        relay.talk_notify_subject = MagicMock(return_value="biff.talk.notify.kai:tty1")
        relay.inbox_notify_subject = MagicMock(
            return_value="biff._test-server.notify.kai"
        )
        relay.wall_notify_subject = MagicMock(
            return_value="biff._test-server.wallnotify"
        )
        relay.get_wall = AsyncMock(return_value=None)
        relay.get_unread_summary = AsyncMock(return_value=UnreadSummary(count=0))

        state = create_state(
            BiffConfig(user="kai", repo_name=_TEST_REPO),
            tmp_path,
            tty="tty1",
            hostname="test-host",
            pwd="/test",
            relay=relay,
        )
        mcp = create_server(state)
        task = asyncio.create_task(poll_inbox(mcp, state))
        await asyncio.sleep(self._FAST_INTERVAL * 3)
        assert subscribe_calls == 4  # talk + inbox + wall + check, startup bind

        # A wedge teardown/give-up close, independent of this poller —
        # exactly what the heartbeat loop's own _force_reconnect does.
        relay.connection_generation = 1
        await asyncio.sleep(self._FAST_INTERVAL * 10)

        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

        assert subscribe_calls > 4  # reconcile ran and rebound all SUBs

    async def test_liveness_rebind_forces_a_recompute(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A stranded-SUB rebind must force a real recompute, not just
        rebind silently.

        A SUB orphaned by a wedge teardown and later rebound may have
        missed a poke published while nothing was listening — core NATS
        has no replay. With no timer backstop, nothing else would ever
        trigger ``get_unread_summary`` again after such a rebind, so a
        message that arrived during the gap would stay undetected
        forever, not just delayed.
        """
        monkeypatch.setattr(
            _descriptions, "_SUB_RECONCILE_INTERVAL", self._FAST_INTERVAL
        )
        nc = AsyncMock()
        subscribe_calls = 0

        async def fake_subscribe(subject: str, *, cb: object) -> AsyncMock:
            del subject, cb
            nonlocal subscribe_calls
            subscribe_calls += 1
            return AsyncMock()

        nc.subscribe = AsyncMock(side_effect=fake_subscribe)

        relay = MagicMock(spec=NatsRelay)
        relay.get_nc = AsyncMock(return_value=nc)
        relay.connection_generation = 0
        relay.talk_notify_subject = MagicMock(return_value="biff.talk.notify.kai:tty1")
        relay.inbox_notify_subject = MagicMock(
            return_value="biff._test-server.notify.kai"
        )
        relay.wall_notify_subject = MagicMock(
            return_value="biff._test-server.wallnotify"
        )
        relay.get_wall = AsyncMock(return_value=None)
        relay.get_unread_summary = AsyncMock(return_value=UnreadSummary(count=0))

        state = create_state(
            BiffConfig(user="kai", repo_name=_TEST_REPO),
            tmp_path,
            tty="tty1",
            hostname="test-host",
            pwd="/test",
            relay=relay,
        )
        mcp = create_server(state)
        task = asyncio.create_task(poll_inbox(mcp, state))
        await asyncio.sleep(self._FAST_INTERVAL * 3)
        assert subscribe_calls == 4  # talk + inbox + wall + check, startup bind
        passes_at_start = relay.get_wall.await_count  # the first pass only

        # A wedge teardown/give-up close, independent of this poller.
        relay.connection_generation = 1
        await asyncio.sleep(self._FAST_INTERVAL * 10)

        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

        assert subscribe_calls > 4  # reconcile ran and rebound all SUBs
        assert relay.get_wall.await_count > passes_at_start  # the rebind recomputed


def _fixed_generation(value: int) -> Callable[[ServerState], int]:
    """Return a ``_relay_generation`` stand-in that always reports *value*."""

    def _gen(_state: ServerState) -> int:
        return value

    return _gen


class TestReconcileTalkSub:
    """The generation-tracked re-subscribe: the wedge x orphaned-SUB fix.

    ``nats-relay.tex`` ``talkSubGen``: the always-on talk SUB must be
    re-established when the relay dials a new client (``_force_reconnect`` /
    ``_on_closed`` orphan it on the closed client) but left untouched on an
    in-place nats-py reconnect (same client replays every SUB).  The
    discriminator is the connection generation, never a ``sub is None`` probe.
    """

    @pytest.fixture
    def state(self, tmp_path: Path) -> ServerState:
        return create_state(
            BiffConfig(user="kai", repo_name=_TEST_REPO),
            tmp_path,
            tty="tty1",
            hostname="test-host",
            pwd="/test",
        )

    @staticmethod
    def _gate() -> _InboxPokeGate:
        return _InboxPokeGate()

    async def test_no_resubscribe_when_generation_unchanged(
        self, state: ServerState, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An in-place reconnect keeps the generation, so the SUB is left as-is.

        nats-py replays every SUB on the same client — re-subscribing would
        leak a duplicate.  This is the case the is-None probe gets right by
        accident and the generation check gets right by construction.
        """
        handle = AsyncMock()
        current = SubscriptionBinding(handle, generation=3)
        calls = 0

        async def _sub(
            _state: ServerState,
            _latch: TalkNotifyLatch,
            _gate: _InboxPokeGate,
        ) -> SubscriptionBinding | None:
            nonlocal calls
            calls += 1
            return SubscriptionBinding(AsyncMock(), 3)

        monkeypatch.setattr(_descriptions, "subscribe_talk", _sub)
        monkeypatch.setattr(_descriptions, "_relay_generation", _fixed_generation(3))

        result = await _reconcile_talk_sub(state, current, _test_latch(), self._gate())

        assert result is current
        assert calls == 0
        handle.unsubscribe.assert_not_awaited()

    async def test_resubscribes_when_client_replaced(
        self, state: ServerState, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A new client (generation advanced) re-establishes the SUB.

        This is the failure the is-None probe misses: the orphaned
        handle is still non-None, so only the generation comparison fires.
        """
        stale = AsyncMock()
        fresh = SubscriptionBinding(AsyncMock(), 4)

        async def _sub(
            _state: ServerState,
            _latch: TalkNotifyLatch,
            _gate: _InboxPokeGate,
        ) -> SubscriptionBinding | None:
            return fresh

        monkeypatch.setattr(_descriptions, "subscribe_talk", _sub)
        monkeypatch.setattr(_descriptions, "_relay_generation", _fixed_generation(4))

        result = await _reconcile_talk_sub(
            state,
            SubscriptionBinding(stale, 3),
            _test_latch(),
            self._gate(),
        )

        assert result is fresh
        stale.unsubscribe.assert_awaited_once()

    async def test_subscribes_when_never_established(
        self, state: ServerState, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A None handle (failed initial subscribe) is retried."""
        fresh = SubscriptionBinding(AsyncMock(), 1)

        async def _sub(
            _state: ServerState,
            _latch: TalkNotifyLatch,
            _gate: _InboxPokeGate,
        ) -> SubscriptionBinding | None:
            return fresh

        monkeypatch.setattr(_descriptions, "subscribe_talk", _sub)
        monkeypatch.setattr(_descriptions, "_relay_generation", _fixed_generation(1))

        result = await _reconcile_talk_sub(state, None, _test_latch(), self._gate())

        assert result is fresh

    async def test_failed_resubscribe_drops_stale(
        self, state: ServerState, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A re-subscribe that fails still drops the orphaned SUB.

        Returning None (not the stale handle) makes the next tick retry via the
        never-established path rather than hold a handle on the dead client.
        """
        stale = AsyncMock()

        async def _sub(
            _state: ServerState,
            _latch: TalkNotifyLatch,
            _gate: _InboxPokeGate,
        ) -> SubscriptionBinding | None:
            return None

        monkeypatch.setattr(_descriptions, "subscribe_talk", _sub)
        monkeypatch.setattr(_descriptions, "_relay_generation", _fixed_generation(5))

        result = await _reconcile_talk_sub(
            state,
            SubscriptionBinding(stale, 2),
            _test_latch(),
            self._gate(),
        )

        assert result is None
        stale.unsubscribe.assert_awaited_once()


class TestInboxPokeGate:
    """Poke-gated recompute with no timer backstop (DES-062, DES-087)."""

    def test_starts_poked_forces_initial_recompute(self) -> None:
        """Recompute on the first check without requiring an incoming poke."""
        gate = _InboxPokeGate()
        assert gate.claim() is True

    def test_no_recompute_with_no_poke(self) -> None:
        """An unpoked tick does not recompute, however long it has been."""
        gate = _InboxPokeGate()
        gate.claim()  # consume the initial forced recompute
        assert gate.claim() is False

    def test_poke_forces_recompute(self) -> None:
        """A marked poke recomputes."""
        gate = _InboxPokeGate()
        gate.claim()
        gate.mark()
        assert gate.claim() is True

    def test_pending_reports_an_unclaimed_poke(self) -> None:
        gate = _InboxPokeGate()
        gate.claim()
        assert gate.pending is False
        gate.mark()
        assert gate.pending is True

    def test_claim_clears_the_poke(self) -> None:
        """A successful ``claim()`` clears the poke flag."""
        gate = _InboxPokeGate()
        gate.mark()
        assert gate.claim() is True  # consumes both the poke and the initial force
        assert gate.claim() is False

    def test_mark_after_claim_is_preserved_for_next_claim(self) -> None:
        """Ordering property (a): a poke that arrives after ``claim()``
        clears the flag (e.g. mid-refresh, while the caller is awaiting)
        is not lost — it survives to be picked up by the next ``claim()``.

        ``claim()`` clears ``_poked`` synchronously before returning, so
        nothing the caller does with the returned ``True`` (including
        awaiting a slow refresh) can race a concurrent ``mark()``.
        """
        gate = _InboxPokeGate()
        gate.claim()  # consume the initial force; simulates "refresh in flight"
        gate.mark()  # a poke arrives while that refresh is still running
        assert gate.claim() is True  # not clobbered — the next tick sees it

    def test_mark_after_failed_refresh_re_arms_retry(self) -> None:
        """Ordering property (b): re-marking after a failed refresh makes
        the very next ``claim()`` due again, instead of waiting for the
        next arrival after a transient failure.
        """
        gate = _InboxPokeGate()
        gate.claim()  # consume the initial force
        # Simulate _active_tick's re-mark-on-failure branch.
        gate.mark()
        assert gate.claim() is True


class TestActiveTickGateOrderingProperties:
    """The two ``_InboxPokeGate`` ordering properties, pinned through the
    real ``_active_tick`` call path rather than by driving the gate
    directly. ``TestInboxPokeGate``'s own tests call ``gate.mark()``/
    ``gate.claim()`` from the test body and never invoke ``_active_tick``
    at all — so they cannot fail if ``_active_tick``'s own
    re-mark-on-failure branch (``if not ok: gate.mark()``) is broken or
    inverted; only these tests, which drive the real branch, can.
    """

    @staticmethod
    def _nats_state(tmp_path: Path) -> tuple[ServerState, MagicMock]:
        relay = MagicMock(spec=NatsRelay)
        relay.get_wall = AsyncMock(return_value=None)
        state = create_state(
            BiffConfig(user="kai", repo_name=_TEST_REPO),
            tmp_path,
            tty="tty1",
            hostname="test-host",
            pwd="/test",
            relay=relay,
        )
        return state, relay


class TestTargetedMessageMarksInboxGate:
    """A targeted (``user:tty``) message's wake poke must mark the shared
    inbox gate, not just wake the poller. Drive the frame ``_publish_talk_notification``
    publishes for a targeted message through the real ``subscribe_talk``
    callback, then assert that the next active tick recomputes and the
    description shows the unread count. A test that called ``gate.mark()``
    by hand instead would bypass the callback — it
    would prove nothing about whether the callback itself marks the gate.
    """

    @staticmethod
    def _nats_state(tmp_path: Path, nc: AsyncMock) -> ServerState:
        relay = MagicMock(spec=NatsRelay)
        relay.connection_generation = 1
        relay.get_nc = AsyncMock(return_value=nc)
        relay.talk_notify_subject = MagicMock(return_value="biff.talk.notify.kai:tty1")
        relay.get_unread_summary = AsyncMock(return_value=UnreadSummary(count=1))
        relay.get_wall = AsyncMock(return_value=None)
        return create_state(
            BiffConfig(user="kai", repo_name=_TEST_REPO),
            tmp_path,
            tty="tty1",
            hostname="test-host",
            pwd="/test",
            relay=relay,
        )


class TestTalkCallbackPreservesWireTypes:
    """Preserve decoded JSON types until TalkNotification validates them.

    Stringifying values first would bypass the string guard: a forged null body
    would become the apparently legitimate message 'None'.
    """

    async def test_forged_null_body_does_not_render_as_the_string_none(
        self, tmp_path: Path
    ) -> None:
        nc = AsyncMock()
        relay = MagicMock(spec=NatsRelay)
        relay.connection_generation = 1
        relay.get_nc = AsyncMock(return_value=nc)
        relay.talk_notify_subject = MagicMock(return_value="biff.talk.notify.kai:tty1")
        state = create_state(
            BiffConfig(user="kai", repo_name=_TEST_REPO),
            tmp_path,
            tty="tty1",
            hostname="test-host",
            pwd="/test",
            relay=relay,
        )
        gate = _InboxPokeGate()

        await subscribe_talk(
            state,
            TalkNotifyLatch.for_resubscribe(logging.getLogger(_TALK_LOGGER)),
            gate,
        )
        on_talk = nc.subscribe.call_args.kwargs["cb"]

        # A forged frame: "body" is JSON null, not a string. "type": "message"
        # makes this a modeled frame (not a wake poke) so it is actually
        # enqueued and observable via drain_for_agent().
        msg = MagicMock()
        msg.data = json.dumps(
            {
                "type": "message",
                "from": "eric",
                "body": None,
                "to_key": "kai:tty1",
                "from_key": "eric:tty2",
            }
        ).encode()
        await on_talk(msg)

        drained = state.talk.drain_for_agent().messages
        assert len(drained) == 1
        # The documented default for a non-str value (empty string), never
        # the stringified "None".
        assert drained[0].nbody == ""


class TestSubscribeTalkLatch:
    """The poller's ``subscribe_talk`` routes failures/successes through the latch.

    A NATS outage fails the re-subscribe on every tick; without the latch the
    old code logged a WARNING+traceback per tick (a flood).  The latch surfaces
    the onset once at WARNING, keeps retries at DEBUG, and logs one INFO on
    recovery — the same onset/recovery discipline as ``_ConnectionHealth``.
    """

    @staticmethod
    def _nats_state(tmp_path: Path) -> tuple[ServerState, MagicMock]:
        relay = MagicMock(spec=NatsRelay)
        relay.get_nc = AsyncMock(side_effect=TimeoutError("wedged"))
        relay.connection_generation = 1
        relay.talk_notify_subject = MagicMock(return_value="biff.talk.kai")
        state = create_state(
            BiffConfig(user="kai", repo_name=_TEST_REPO),
            tmp_path,
            tty="tty1",
            hostname="test-host",
            pwd="/test",
            relay=relay,
        )
        return state, relay

    async def test_failure_then_recovery_logs_once_each(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        state, relay = self._nats_state(tmp_path)
        latch = TalkNotifyLatch.for_resubscribe(logging.getLogger(_TALK_LOGGER))
        gate = _InboxPokeGate()

        with caplog.at_level(logging.DEBUG, logger=_TALK_LOGGER):
            # onset — WARNING
            assert await subscribe_talk(state, latch, gate) is None
            # retry — DEBUG
            assert await subscribe_talk(state, latch, gate) is None

            warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
            assert len(warnings) == 1  # not one per tick

            relay.get_nc = AsyncMock(return_value=AsyncMock())  # NATS recovers
            sub = await subscribe_talk(state, latch, gate)

        assert sub is not None
        infos = [r for r in caplog.records if r.levelno == logging.INFO]
        assert len(infos) == 1  # one recovery line


class TestSubscribeInboxNotify:
    """``subscribe_inbox_notify`` establishes the broadcast wake-poke SUB.

    Mirrors ``TestSubscribeTalkLatch``: a NATS outage routes failure/success
    through the latch (onset WARNING, retries DEBUG, one recovery INFO).
    """

    @staticmethod
    def _nats_state(tmp_path: Path) -> tuple[ServerState, MagicMock]:
        relay = MagicMock(spec=NatsRelay)
        relay.get_nc = AsyncMock(side_effect=TimeoutError("wedged"))
        relay.connection_generation = 1
        relay.inbox_notify_subject = MagicMock(
            return_value="biff-dev._test-server.notify.kai"
        )
        state = create_state(
            BiffConfig(user="kai", repo_name=_TEST_REPO),
            tmp_path,
            tty="tty1",
            hostname="test-host",
            pwd="/test",
            relay=relay,
        )
        return state, relay

    async def test_returns_none_for_non_nats_relay(self, state: ServerState) -> None:
        """LocalRelay (the default test relay) has no push mechanism."""
        gate = _InboxPokeGate()
        result = await subscribe_inbox_notify(state, _test_latch(), gate)
        assert result is None

    async def test_subscribes_on_the_repo_scoped_subject(self, tmp_path: Path) -> None:
        state, relay = self._nats_state(tmp_path)
        relay.get_nc = AsyncMock(return_value=AsyncMock())
        gate = _InboxPokeGate()
        sub = await subscribe_inbox_notify(state, _test_latch(), gate)
        assert sub is not None
        assert sub.generation == 1
        relay.inbox_notify_subject.assert_called_once_with("_test-server", "kai")

    async def test_callback_marks_gate_and_wakes(self, tmp_path: Path) -> None:
        """The callback marks the poke gate and wakes the poller — nothing else."""
        state, relay = self._nats_state(tmp_path)
        nc = AsyncMock()
        relay.get_nc = AsyncMock(return_value=nc)
        gate = _InboxPokeGate()
        gate.claim()  # consume the initial forced recompute

        await subscribe_inbox_notify(state, _test_latch(), gate)
        callback = nc.subscribe.call_args.kwargs["cb"]
        await callback(object())

        assert gate.claim() is True
        assert state.wake.is_set

    async def test_failure_then_recovery_logs_once_each(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        state, relay = self._nats_state(tmp_path)
        gate = _InboxPokeGate()
        latch = TalkNotifyLatch.for_resubscribe(logging.getLogger(_TALK_LOGGER))

        with caplog.at_level(logging.DEBUG, logger=_TALK_LOGGER):
            assert await subscribe_inbox_notify(state, latch, gate) is None
            assert await subscribe_inbox_notify(state, latch, gate) is None

            warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
            assert len(warnings) == 1  # not one per tick

            relay.get_nc = AsyncMock(return_value=AsyncMock())  # NATS recovers
            sub = await subscribe_inbox_notify(state, latch, gate)

        assert sub is not None
        infos = [r for r in caplog.records if r.levelno == logging.INFO]
        assert len(infos) == 1  # one recovery line


class TestSubscribeWallNotify:
    """Check that wall changes wake the poller through a repo-scoped poke.

    The signal is user-independent because the wall is a team broadcast.
    Without it, a peer must wait for its next scheduled tick.
    """

    @staticmethod
    def _nats_state(tmp_path: Path) -> tuple[ServerState, MagicMock]:
        relay = MagicMock(spec=NatsRelay)
        relay.get_nc = AsyncMock(side_effect=TimeoutError("wedged"))
        relay.connection_generation = 1
        relay.wall_notify_subject = MagicMock(
            return_value="biff-dev._test-server.wallnotify"
        )
        state = create_state(
            BiffConfig(user="kai", repo_name=_TEST_REPO),
            tmp_path,
            tty="tty1",
            hostname="test-host",
            pwd="/test",
            relay=relay,
        )
        return state, relay

    async def test_returns_none_for_non_nats_relay(self, state: ServerState) -> None:
        """LocalRelay (the default test relay) has no push mechanism."""
        result = await subscribe_wall_notify(state, _test_latch())
        assert result is None

    async def test_subscribes_on_the_repo_scoped_subject(self, tmp_path: Path) -> None:
        """The SUB binds the repo-scoped, user-independent wall subject."""
        state, relay = self._nats_state(tmp_path)
        relay.get_nc = AsyncMock(return_value=AsyncMock())
        sub = await subscribe_wall_notify(state, _test_latch())
        assert sub is not None
        assert sub.generation == 1
        # Repo only — no user argument (a wall is a team broadcast).
        relay.wall_notify_subject.assert_called_once_with("_test-server")

    async def test_callback_wakes_without_marking_gate(self, tmp_path: Path) -> None:
        """The callback wakes the poller and nothing else.

        Unlike the inbox-notify callback it does NOT mark a poke gate: the
        wall read in ``_active_tick`` is unconditional per tick, so waking the
        tick is sufficient.
        """
        state, relay = self._nats_state(tmp_path)
        nc = AsyncMock()
        relay.get_nc = AsyncMock(return_value=nc)

        await subscribe_wall_notify(state, _test_latch())
        callback = nc.subscribe.call_args.kwargs["cb"]
        await callback(object())

        assert state.wake.is_set

    async def test_failure_then_recovery_logs_once_each(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A NATS outage latches: one WARNING onset, one INFO recovery."""
        state, relay = self._nats_state(tmp_path)
        latch = TalkNotifyLatch.for_resubscribe(logging.getLogger(_TALK_LOGGER))

        with caplog.at_level(logging.DEBUG, logger=_TALK_LOGGER):
            assert await subscribe_wall_notify(state, latch) is None
            assert await subscribe_wall_notify(state, latch) is None

            warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
            assert len(warnings) == 1  # not one per tick

            relay.get_nc = AsyncMock(return_value=AsyncMock())  # NATS recovers
            sub = await subscribe_wall_notify(state, latch)

        assert sub is not None
        infos = [r for r in caplog.records if r.levelno == logging.INFO]
        assert len(infos) == 1  # one recovery line

    async def test_reconcile_rebinds_on_generation_bump(
        self, state: ServerState, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A client swap (generation bump) rebinds the wall-notify SUB.

        Mirrors the talk/inbox reconcile: a background wedge teardown that
        advances ``connection_generation`` past the SUB must trigger a
        re-subscribe so the wall poke keeps reaching this session.
        """
        handle = AsyncMock()
        current = SubscriptionBinding(handle, generation=2)
        calls = 0

        async def _sub(
            _state: ServerState,
            _latch: TalkNotifyLatch,
        ) -> SubscriptionBinding | None:
            nonlocal calls
            calls += 1
            return SubscriptionBinding(AsyncMock(), 5)

        monkeypatch.setattr(_descriptions, "subscribe_wall_notify", _sub)
        monkeypatch.setattr(_descriptions, "_relay_generation", _fixed_generation(5))

        result = await _reconcile_wall_notify_sub(
            state,
            current,
            _test_latch(),
            _InboxPokeGate(),
        )

        assert result is not current
        assert result is not None
        assert result.generation == 5
        assert calls == 1
        handle.unsubscribe.assert_awaited_once()  # old SUB torn down


class TestReconcileInboxNotifySub:
    """The generation-tracked re-subscribe, generalized to the inboxNotify kind.

    Same fix as ``TestReconcileTalkSub``, applied to the second always-on
    SUB the ``SubKind``-indexed family (``nats-relay.tex`` ``subGen``) adds.
    """

    @pytest.fixture
    def state(self, tmp_path: Path) -> ServerState:
        return create_state(
            BiffConfig(user="kai", repo_name=_TEST_REPO),
            tmp_path,
            tty="tty1",
            hostname="test-host",
            pwd="/test",
        )

    @staticmethod
    def _gate() -> _InboxPokeGate:
        return _InboxPokeGate()

    async def test_no_resubscribe_when_generation_unchanged(
        self, state: ServerState, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        handle = AsyncMock()
        current = SubscriptionBinding(handle, generation=3)
        calls = 0

        async def _sub(
            _state: ServerState,
            _latch: TalkNotifyLatch,
            _gate: _InboxPokeGate,
        ) -> SubscriptionBinding | None:
            nonlocal calls
            calls += 1
            return SubscriptionBinding(AsyncMock(), 3)

        monkeypatch.setattr(_descriptions, "subscribe_inbox_notify", _sub)
        monkeypatch.setattr(_descriptions, "_relay_generation", _fixed_generation(3))

        result = await _reconcile_inbox_notify_sub(
            state,
            current,
            _test_latch(),
            self._gate(),
        )

        assert result is current
        assert calls == 0
        handle.unsubscribe.assert_not_awaited()

    async def test_resubscribes_when_client_replaced(
        self, state: ServerState, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        stale = AsyncMock()
        fresh = SubscriptionBinding(AsyncMock(), 4)

        async def _sub(
            _state: ServerState,
            _latch: TalkNotifyLatch,
            _gate: _InboxPokeGate,
        ) -> SubscriptionBinding | None:
            return fresh

        monkeypatch.setattr(_descriptions, "subscribe_inbox_notify", _sub)
        monkeypatch.setattr(_descriptions, "_relay_generation", _fixed_generation(4))

        result = await _reconcile_inbox_notify_sub(
            state,
            SubscriptionBinding(stale, 3),
            _test_latch(),
            self._gate(),
        )

        assert result is fresh
        stale.unsubscribe.assert_awaited_once()

    async def test_subscribes_when_never_established(
        self, state: ServerState, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fresh = SubscriptionBinding(AsyncMock(), 1)

        async def _sub(
            _state: ServerState,
            _latch: TalkNotifyLatch,
            _gate: _InboxPokeGate,
        ) -> SubscriptionBinding | None:
            return fresh

        monkeypatch.setattr(_descriptions, "subscribe_inbox_notify", _sub)
        monkeypatch.setattr(_descriptions, "_relay_generation", _fixed_generation(1))

        result = await _reconcile_inbox_notify_sub(
            state, None, _test_latch(), self._gate()
        )

        assert result is fresh


class TestNotifySendTimeout:
    """A wedged send under ``_notify_lock`` must not hold the lock forever.

    notification.tex and notification-race.tex prove SAFETY treating every
    send as atomic; neither has a notion of a send that never returns.
    ``_NOTIFY_SEND_TIMEOUT`` is the liveness measure layered on top of that
    proof — bounding the lock hold turns a stalled transport into the same
    recorded drop a genuine send failure already produces (the timeout is
    caught by the same handler as a transport failure in ``ListChanged``), rather
    than starving the poller and every belt-path tool call indefinitely.
    """

    async def test_suspenders_send_timeout_rearms_and_releases_lock(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A suspenders send that never returns is bounded by
        ``_NOTIFY_SEND_TIMEOUT``, re-arms the drop exactly like a raised
        send failure, and — critically — releases the lock afterward, so a
        subsequent notify is not permanently wedged behind it.
        """
        from mcp.server.session import ServerSession

        # A short patched timeout, not a real wall-clock delay, keeps this
        # test fast — the hang below never resolves on its own, so only
        # the timeout ends the wait.
        monkeypatch.setattr(handshake_delivery, "_NOTIFY_SEND_TIMEOUT", 0.05)

        never_set = asyncio.Event()
        wedged_session = MagicMock(spec=ServerSession)

        async def _hang(*_args: object, **_kwargs: object) -> None:
            await never_set.wait()

        wedged_session.send_tool_list_changed = AsyncMock(side_effect=_hang)
        PROCESS_SESSION.handshake_delivery._session = wedged_session

        # Wrapped in an outer wait_for as a safety net only: if the inner
        # timeout failed to bound the send, this call would hang forever
        # instead of failing the test with a clear timeout error.
        await asyncio.wait_for(PROCESS_SESSION.handshake_delivery.notify(), timeout=5.0)

        wedged_session.send_tool_list_changed.assert_awaited_once()
        # Re-armed exactly like a raised send failure — the timeout routes
        # into the same failure->re-arm path, not a new one.
        assert PROCESS_SESSION.handshake_delivery._pending_notify
        session_after_timeout: object = PROCESS_SESSION.handshake_delivery._session
        assert session_after_timeout is None  # dead/wedged session cleared

        # Prove the lock was released, not left held by the timed-out
        # send: it must not be locked, and a fresh notify (capture_session's
        # flush, since _pending_notify is set) must complete immediately
        # rather than blocking behind a wedged holder.
        assert not PROCESS_SESSION.handshake_delivery._lock.locked()
        reconnected = MagicMock(spec=ServerSession)
        reconnected.send_tool_list_changed = AsyncMock()
        await asyncio.wait_for(
            PROCESS_SESSION.handshake_delivery.capture_session(reconnected), timeout=5.0
        )

        reconnected.send_tool_list_changed.assert_awaited_once()
        assert not PROCESS_SESSION.handshake_delivery._pending_notify
