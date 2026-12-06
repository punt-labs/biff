"""Compare push-driven broadcast detection with an explicit read.

Push trials use relay delivery, including its notification poke. Poke-less
trials publish directly to JetStream, so nothing wakes biffd's read of the
receiver's session: its own poll in ``push_rig`` is a minute away, and only an
explicit read finds the message.

biffd announces a fall of the count (mail read) only on its next pass, never on
the read itself, so after a read the description keeps the old count until then.
The trials therefore never wait for a drop: push trial *i* waits for the count to
rise to *i + 1*, and a poke-less trial checks that the description did not change.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from typing import TYPE_CHECKING, Any

import pytest

from biff.models import Message

if TYPE_CHECKING:
    from fastmcp import Client

    from biff.models import BiffConfig
    from biff.nats_relay import NatsRelay
    from tests._daemon_rig import DaemonRig

pytestmark = pytest.mark.nats_local

_TRIALS = 3

# Longer than the retired 2s poll tick: a poke-less message that no timer
# finds in this window is not going to be found by one.
_NO_TIMER_WAIT = 3.0

# Bounds a single push trial's wait for the description to reflect the new
# unread count.  Generous so a slow CI runner doesn't turn a real detection
# into a false miss (the -1.0 sentinel below is what a genuine miss reports).
_TRIAL_TIMEOUT = 6.0


async def _publish_broadcast_without_poke(
    sender: NatsRelay, *, to_user: str, from_user: str, body: str
) -> None:
    """Publish a broadcast message straight to JetStream, bypassing the poke.

    The message lands in the durable inbox without a wake poke, so nothing but
    an explicit read finds it.

    Uses ``sender``'s own JetStream context and subject-naming method
    (private, white-box access — mirrors ``test_inbox_push.py``'s
    ``TestPokeSubjectDoesNotCollideWithInboxStream`` and
    ``test_push_demo.py``'s docker-tier counterpart) instead of a second
    bare connection and a hand-copied subject string, so this helper
    can never silently drift from ``deliver()``'s own subject shape.
    """
    js, _ = await sender._ensure_connected()  # white-box bypass, see docstring
    msg = Message(from_user=from_user, to_user=to_user, body=body)
    subject = sender._user_subject(to_user)  # white-box bypass, see docstring
    await js.publish(  # pyright: ignore[reportUnknownMemberType]
        subject,
        msg.model_dump_json().encode(),
        headers={"Nats-Msg-Id": str(uuid.uuid4())},
    )


async def _read_messages_description(client: Client[Any]) -> str:
    """Return the read_messages tool description as the client lists it."""
    tools = await client.list_tools()
    return next(t.description or "" for t in tools if t.name == "read_messages")


async def _wait_for_unread_description(
    client: Client[Any], *, count: int, timeout: float
) -> float | None:
    """Poll ``list_tools()`` until ``read_messages`` shows *count* unread.

    Returns the ``time.monotonic()`` reading at the moment the mutated
    description was observed, or ``None`` on timeout (the caller
    converts this to the ``-1.0`` miss sentinel).
    """
    shown = f"({count} unread)"
    deadline = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < deadline:
        if shown in await _read_messages_description(client):
            return time.monotonic()
        await asyncio.sleep(0.1)
    return None


async def _drain_inbox(client: Client[Any]) -> None:
    """Reset ``kai``'s inbox to zero unread between trials."""
    await client.call_tool("read_messages", {})


class _LatencyTrials:
    """Runs one arm (push or poll) of the A/B comparison and reports results.

    Not a domain entity biff ships — a throwaway measurement harness
    scoped to this one test module, so it lives here rather than in
    ``src/biff/testing``.
    """

    __slots__ = ("_client", "_user")

    def __init__(self, client: Client[Any], user: str) -> None:
        self._client = client
        self._user = user

    async def run_push(self, sender: NatsRelay) -> list[float]:
        """Measure push-path (real ``deliver()``) latency, ``_TRIALS`` times.

        The inbox is drained once, after the last trial: trial *i* is detected
        when the announced count rises to *i + 1*, which only its own poke can
        cause inside the trial's wait.
        """
        latencies: list[float] = []
        for i in range(_TRIALS):
            t_send = time.monotonic()
            await sender.deliver(
                Message(
                    from_user="eric",
                    to_user=self._session_user(),
                    body=f"push trial {i}",
                )
            )
            t_recv = await _wait_for_unread_description(
                self._client, count=i + 1, timeout=_TRIAL_TIMEOUT
            )
            latencies.append(t_recv - t_send if t_recv is not None else -1.0)
        await _drain_inbox(self._client)
        return latencies

    async def run_unpoked(self, sender: NatsRelay) -> list[bool]:
        """For each trial, whether the poke-less message stayed undetected.

        A trial passes (``True``) when the description is unchanged after
        ``_NO_TIMER_WAIT`` and an explicit ``read_messages`` then returns the
        message.
        """
        outcomes: list[bool] = []
        for i in range(_TRIALS):
            before = await _read_messages_description(self._client)
            await _publish_broadcast_without_poke(
                sender,
                to_user=self._session_user(),
                from_user="eric",
                body=f"unpoked trial {i}",
            )
            await asyncio.sleep(_NO_TIMER_WAIT)
            undetected = await _read_messages_description(self._client) == before
            result = await self._client.call_tool("read_messages", {})
            outcomes.append(undetected and f"unpoked trial {i}" in str(result))
        return outcomes

    def _session_user(self) -> str:
        return self._user


def _print_comparison(push: list[float], unpoked: list[bool]) -> None:
    """Print the push latencies and the poke-less outcomes."""
    push_valid = [t for t in push if t >= 0]
    push_missed = sum(1 for t in push if t < 0)

    print(f"\n{'Path':<8} {'Avg (ms)':>10} {'Max (ms)':>10} {'Missed':>8}")
    print("-" * 40)
    if push_valid:
        print(
            f"{'push':<8} "
            f"{sum(push_valid) * 1000 / len(push_valid):>10.1f} "
            f"{max(push_valid) * 1000:>10.1f} "
            f"{push_missed:>8}"
        )
    held = sum(unpoked)
    print(f"\nno poke: {held}/{len(unpoked)} waited for an explicit read")


class TestPushVsPollLatency:
    """Push detects a broadcast; with no poke, no timer does."""

    async def test_push_beats_poll(
        self, push_rig: DaemonRig, config: BiffConfig, sender: NatsRelay
    ) -> None:
        kai = await push_rig.attach(config, feed=True)
        await asyncio.sleep(1.0)  # let biffd's push feed subscribe

        trials = _LatencyTrials(kai.client, config.user)
        push_latencies = await trials.run_push(sender)
        unpoked = await trials.run_unpoked(sender)

        _print_comparison(push_latencies, unpoked)

        push_missed = sum(1 for t in push_latencies if t < 0)
        assert not push_missed, f"push missed {push_missed}/{_TRIALS} detections"
        push_avg = sum(push_latencies) / len(push_latencies)

        # Generous, CI-stable margin: push resolves in under 2s regardless
        # of runner slowness.
        assert push_avg < 2.0, f"push averaged {push_avg * 1000:.1f}ms, expected < 2s"
        assert all(unpoked), f"a timer found a poke-less message: {unpoked}"
