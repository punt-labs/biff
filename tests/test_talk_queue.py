"""Tests for the bounded talk frame queue (biff.daemon.domain.talk_queue)."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from biff.daemon.domain.talk_queue import TalkQueue
from biff.wire.invite_expiry import InviteExpiry
from biff.wire.talk_types import TalkNotification

if TYPE_CHECKING:
    import pytest


def _frame(kind: str, user: str, body: str = "") -> TalkNotification:
    return TalkNotification.from_payload(
        {
            "type": kind,
            "from": user,
            "from_key": f"{user}:key",
            "to_key": "kai:key",
            "body": body,
        }
    )


def _bodies(queue: TalkQueue) -> list[str]:
    return [n.nbody for n in queue.notifications()]


class TestPush:
    def test_interrupted_read_preserves_the_original_arrival(self) -> None:
        queue = TalkQueue(3)
        queue.push(_frame("message", "eric", "undelivered"))
        before = queue.arrival_marks()
        frames = [item.notif for item in queue.take_all()]
        queue.requeue(frames)
        assert "message" in before
        assert queue.arrival_marks() == before

    def test_same_tick_replacement_has_a_new_mark(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("time.monotonic", lambda: 10.0)
        queue = TalkQueue(1)
        queue.push(_frame("message", "eric"))
        first = queue.arrival_marks()["message"]
        queue.take_all()
        assert not queue.arrival_marks()
        queue.push(_frame("message", "eric"))
        assert queue.arrival_marks()["message"] > first

    def test_frames_wait_oldest_first(self) -> None:
        queue = TalkQueue(10)
        for body in ("a", "b", "c"):
            queue.push(_frame("message", "eric", body))
        assert _bodies(queue) == ["a", "b", "c"]

    def test_the_oldest_frame_is_dropped_at_the_limit(self) -> None:
        queue = TalkQueue(2)
        for body in ("a", "b", "c"):
            queue.push(_frame("message", "eric", body))
        assert _bodies(queue) == ["b", "c"]

    def test_drops_are_counted_until_taken(self) -> None:
        queue = TalkQueue(1)
        for body in ("a", "b", "c"):
            queue.push(_frame("message", "eric", body))
        assert (queue.take_dropped(), queue.take_dropped()) == (2, 0)

    def test_a_long_flood_logs_one_warning(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        queue = TalkQueue(1)
        with caplog.at_level(logging.WARNING, logger="biff.daemon.domain.talk_queue"):
            for _ in range(5):
                queue.push(_frame("message", "eric"))
        assert len(caplog.records) == 1


class TestRequeue:
    def test_frames_go_back_ahead_of_newer_ones(self) -> None:
        queue = TalkQueue(10)
        queue.push(_frame("message", "eric", "new"))
        queue.requeue([_frame("message", "eric", "a"), _frame("message", "eric", "b")])
        assert _bodies(queue) == ["a", "b", "new"]

    def test_over_the_limit_the_requeued_head_is_dropped_first(self) -> None:
        queue = TalkQueue(2)
        queue.push(_frame("message", "eric", "new"))
        queue.requeue([_frame("message", "eric", "a"), _frame("message", "eric", "b")])
        assert (_bodies(queue), queue.take_dropped()) == (["b", "new"], 1)


class TestTaking:
    def test_take_all_empties_the_queue_in_order(self) -> None:
        queue = TalkQueue(10)
        for body in ("a", "b"):
            queue.push(_frame("message", "eric", body))
        taken = [q.notif.nbody for q in queue.take_all()]
        assert (taken, len(queue)) == (["a", "b"], 0)

    def test_take_invites_leaves_other_frames_in_place(self) -> None:
        queue = TalkQueue(10)
        queue.push(_frame("message", "eric", "a"))
        queue.push(_frame("invite", "priya"))
        queue.push(_frame("message", "eric", "b"))
        taken = [q.notif.nfrom for q in queue.take_invites()]
        assert (taken, _bodies(queue)) == (["priya"], ["a", "b"])

    def test_invite_senders_are_distinct_and_in_arrival_order(self) -> None:
        queue = TalkQueue(10)
        for kind, user in (
            ("invite", "priya"),
            ("message", "eric"),
            ("invite", "dana"),
            ("invite", "priya"),
        ):
            queue.push(_frame(kind, user))
        assert queue.invite_senders() == ("priya", "dana")


class TestWithdraw:
    def test_the_invite_with_the_matching_key_is_removed(self) -> None:
        queue = TalkQueue(10)
        queue.push(_frame("invite", "priya"))
        assert queue.withdraw("priya", "priya:key") is True
        assert len(queue) == 0

    def test_another_session_s_key_removes_nothing(self) -> None:
        queue = TalkQueue(10)
        queue.push(_frame("invite", "priya"))
        assert queue.withdraw("priya", "priya:other") is False
        assert len(queue) == 1


class TestExpiry:
    def test_only_stale_invites_are_dropped_and_counted(self) -> None:
        queue = TalkQueue(10)
        queue.push(_frame("invite", "priya"))
        queue.push(_frame("message", "eric", "kept"))
        stale = InviteExpiry(0.0)
        assert (queue.expire(stale, 1e12), _bodies(queue)) == (1, ["kept"])

    def test_a_fresh_invite_survives(self) -> None:
        queue = TalkQueue(10)
        queue.push(_frame("invite", "priya"))
        assert queue.expire(InviteExpiry(1e9), 0.0) == 0


class TestRequeueOverflowWarning:
    def test_a_requeue_overflow_logs_one_warning(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        queue = TalkQueue(2)
        queue.push(_frame("message", "eric", "new"))
        with caplog.at_level(logging.WARNING, logger="biff.daemon.domain.talk_queue"):
            queue.requeue(
                [_frame("message", "eric", "a"), _frame("message", "eric", "b")]
            )
        assert len(caplog.records) == 1

    def test_a_push_flood_after_a_requeue_overflow_does_not_warn_again(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        queue = TalkQueue(2)
        queue.push(_frame("message", "eric", "new"))
        queue.requeue([_frame("message", "eric", "a"), _frame("message", "eric", "b")])
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="biff.daemon.domain.talk_queue"):
            queue.push(_frame("message", "eric", "c"))
        assert caplog.records == []
