"""Two sessions hold a conversation through biffd: invite, accept, lines, end."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import TYPE_CHECKING, cast

import pytest

from biff.client.errors import DaemonError
from biff.commands.cli_daemon_wire import WireResult
from biff.commands.cli_talk_outcome import TalkOutcome
from biff.daemon.domain.talk_queue import MAX_TALK_QUEUE
from biff.daemon.operations._talk_accept import Acceptance
from biff.daemon.operations.talk_methods import TalkMethods
from biff.wire._formatting import HEADER_PREFIX
from biff.wire.command_result import CommandResult
from biff.wire.formatting import format_talk_end
from biff.wire.invite_expiry import InviteExpiry
from tests.test_daemon.talk_bus import TalkBus

if TYPE_CHECKING:
    from collections.abc import Callable

    from biff.client.connection import DaemonClient
    from biff.wire.frames import Event
    from tests.test_daemon.conftest import Harness


def _data(result: object) -> dict[str, object]:
    return cast("dict[str, dict[str, object]]", result)["data"]


async def _tty(client: DaemonClient) -> str:
    return cast("str", _data(await client.request("status"))["tty_name"])


class _Pair:
    """Kai and eric attached to one daemon, each knowing the other's address."""

    def __init__(self, kai: DaemonClient, eric: DaemonClient) -> None:
        self.kai = kai
        self.eric = eric
        self.kai_at = ""
        self.eric_at = ""

    async def introduce(self) -> None:
        self.kai_at = f"kai:{await _tty(self.kai)}"
        self.eric_at = f"eric:{await _tty(self.eric)}"

    async def say(self, who: DaemonClient, to: str, text: str) -> None:
        reply = cast(
            "dict[str, object]", await who.request("talk", to=to, message=text)
        )
        assert reply["error"] is False, reply["text"]

    async def read(self, who: DaemonClient) -> dict[str, object]:
        return _data(await who.request("talk_read"))

    async def connect(self) -> None:
        """Kai invites, eric accepts, kai learns of the accept."""
        await self.say(self.kai, self.eric_at, "")
        await self.read(self.eric)
        await self.say(self.eric, self.kai_at, "")
        await self.read(self.kai)


@pytest.fixture
async def pair(harness: Harness, bus: TalkBus) -> _Pair:
    assert bus is not None
    both = _Pair(
        await harness.connect("s-kai", "kai"), await harness.connect("s-eric", "eric")
    )
    await both.introduce()
    return both


async def test_an_invite_is_pending_for_the_invitee(pair: _Pair) -> None:
    await pair.say(pair.kai, pair.eric_at, "")
    seen = await pair.read(pair.eric)
    invites = cast("list[dict[str, str]]", seen["invites"])
    assert [(i["from"], i["tty"]) for i in invites] == [
        ("kai", pair.kai_at.split(":")[1])
    ]


async def test_three_lines_each_way_arrive_exactly(pair: _Pair) -> None:
    await pair.connect()
    for n in (1, 2, 3):
        await pair.say(pair.kai, pair.eric_at, f"kai says {n}")
    for n in (1, 2, 3):
        await pair.say(pair.eric, pair.kai_at, f"eric says {n}")
    at_eric = await pair.read(pair.eric)
    at_kai = await pair.read(pair.kai)
    assert at_eric["lines"] == [
        f"{HEADER_PREFIX}{pair.kai_at}: kai says {n}" for n in (1, 2, 3)
    ]
    assert at_kai["lines"] == [
        f"{HEADER_PREFIX}{pair.eric_at}: eric says {n}" for n in (1, 2, 3)
    ]


async def test_a_line_is_drained_once(pair: _Pair) -> None:
    await pair.connect()
    await pair.say(pair.kai, pair.eric_at, "once")
    await pair.read(pair.eric)
    assert (await pair.read(pair.eric))["lines"] == []


async def test_talk_display_retries_only_the_original_run(
    pair: _Pair, harness: Harness
) -> None:
    await pair.connect()
    await pair.say(pair.kai, pair.eric_at, "private line")
    first = await pair.eric.request_held("talk_read", hold=True)
    assert "private line" in str(_data(first.result)["lines"])
    await pair.eric.close()
    resumed = await harness.connect("s-eric", "eric")
    retry = await resumed.request_held("talk_read", hold=True)
    assert retry.result == first.result
    replacement = await harness.connect("s-eric", "eric", main_agent_id="m2")
    assert "private line" not in str(await replacement.request("talk_read", hold=True))


async def test_unbound_talk_reader_cannot_claim_a_held_line(
    pair: _Pair, harness: Harness
) -> None:
    await pair.connect()
    await pair.say(pair.kai, pair.eric_at, "only for eric")
    held = await pair.eric.request_held("talk_read", hold=True)
    unbound = await harness.connect("s-eric", "eric", main_agent_id="")
    with pytest.raises(DaemonError, match="Inactive Talk reader"):
        await unbound.request("talk_read", hold=True)
    with pytest.raises(DaemonError, match="unknown param"):
        await pair.eric.request("talk_read", hold=True, other=True)
    assert await pair.eric.request("talk_read", hold=True) == held.result
    assert not _data(await pair.eric.request("talk_read", hold=False))["lines"]


async def test_unconfirmed_invite_remains_visible_after_expiry(
    pair: _Pair, monkeypatch: pytest.MonkeyPatch
) -> None:
    await pair.say(pair.kai, pair.eric_at, "")
    held = await pair.eric.request_held("talk_read", hold=True)
    assert _data(held.result)["invites"]
    monkeypatch.setattr("biff.daemon.operations.talk_inbox._EXPIRY", InviteExpiry(0.0))
    assert await pair.eric.request("talk_read", hold=True) == held.result
    assert not _data(await pair.eric.request("talk_read", hold=True))["invites"]


async def test_oversized_talk_batch_advances_only_after_each_display(
    pair: _Pair, monkeypatch: pytest.MonkeyPatch
) -> None:
    await pair.connect()
    lines = [f"line {i} " + '界"\\' * 60 for i in range(8)]
    for line in lines:
        await pair.say(pair.kai, pair.eric_at, line)
    monkeypatch.setattr("biff.daemon.operations.read_method.READ_BUDGET_BYTES", 2048)
    monkeypatch.setattr("biff.daemon.operations.request_answerer.MAX_FRAME_BYTES", 4096)
    received: list[str] = []
    fragments: list[str] = []
    for index in range(1, 100):
        held = await pair.eric.request_held("talk_read", hold=True)
        assert await pair.eric.request("talk_read", hold=True) == held.result
        frame = cast("dict[str, object]", held.result)
        received.append(str(frame["text"]))
        page = _data(held.result)
        assert page["index"] == index
        assert page["total"] == index + cast("int", frame["more"])
        fragments.append(str(page["json_fragment"]))
        if not frame.get("more"):
            break
    assert len(received) > 1
    data = json.loads("".join(fragments))
    standing = f"\nIn a talk with {pair.kai_at}."
    assert "".join(received).endswith(standing)
    shown = "".join(received).removesuffix(standing)
    assert "\n".join(data["lines"]) == shown
    assert len(data["messages"]) == len(lines)
    assert data["phase"] == "connected"
    assert shown == "\n".join(f"{HEADER_PREFIX}{pair.kai_at}: {line}" for line in lines)
    assert _data(await pair.eric.request("talk_read", hold=True))["lines"] == []


async def test_an_ordinary_reader_cannot_overtake_a_held_batch(
    pair: _Pair, harness: Harness
) -> None:
    await pair.connect()
    sibling = await harness.connect("s-eric", "eric")
    await pair.say(pair.kai, pair.eric_at, "earlier")
    first = await pair.eric.request_held("talk_read", hold=True)
    await pair.say(pair.kai, pair.eric_at, "later")
    with pytest.raises(DaemonError, match="awaits display"):
        await sibling.request("talk_read")
    assert "earlier" in str(first.result)
    await first.confirm()
    assert "later" in str(await sibling.request("talk_read"))


async def test_old_talk_confirmation_cannot_clear_a_new_batch(pair: _Pair) -> None:
    await pair.connect()
    await pair.say(pair.kai, pair.eric_at, "first line")
    first = await pair.eric.request_held("talk_read", hold=True)
    await pair.say(pair.kai, pair.eric_at, "second line")
    retry = await pair.eric.request_held("talk_read", hold=True)
    assert first.result == retry.result
    await retry.confirm()
    second = await pair.eric.request_held("talk_read", hold=True)
    assert "second line" in str(_data(second.result)["lines"])
    await first.confirm()
    assert await pair.eric.request("talk_read", hold=True) == second.result
    assert _data(await pair.eric.request("talk_read", hold=True))["lines"] == []


@pytest.mark.parametrize("hangs_up", ["kai", "eric"])
async def test_either_side_can_end_the_talk(pair: _Pair, hangs_up: str) -> None:
    await pair.connect()
    leaver, stayer = (
        (pair.kai, pair.eric) if hangs_up == "kai" else (pair.eric, pair.kai)
    )
    label = pair.kai_at if hangs_up == "kai" else pair.eric_at
    ended = cast("dict[str, object]", await leaver.request("talk_end"))
    assert _data(ended) == {"ended": True, "notes": []}
    seen = await pair.read(stayer)
    assert (seen["ended"], seen["lines"]) == (True, [format_talk_end(label)])


async def test_a_read_after_the_hangup_ends_with_it_and_names_no_talk(
    pair: _Pair,
) -> None:
    await pair.connect()
    await pair.eric.request("talk_end")
    text = (await _read_text(pair.kai)).split("\n")
    assert text[-1] == format_talk_end(pair.eric_at)
    assert not any(line.startswith("In a talk with") for line in text)


async def test_ending_with_no_talk_says_so(pair: _Pair) -> None:
    ended = cast("dict[str, object]", await pair.kai.request("talk_end"))
    assert _data(ended) == {"ended": False, "notes": []}


async def test_an_unanswered_invite_expires(
    pair: _Pair, monkeypatch: pytest.MonkeyPatch
) -> None:
    await pair.say(pair.kai, pair.eric_at, "")
    monkeypatch.setattr("biff.daemon.operations.talk_inbox._EXPIRY", InviteExpiry(0.0))
    seen = await pair.read(pair.eric)
    assert seen["invites"] == []


async def test_the_queue_keeps_the_newest_hundred_lines(pair: _Pair) -> None:
    await pair.connect()
    total = MAX_TALK_QUEUE + 20
    for n in range(total):
        await pair.say(pair.kai, pair.eric_at, f"line {n}")
    seen = await pair.read(pair.eric)
    lines = cast("list[str]", seen["lines"])
    assert len(lines) == MAX_TALK_QUEUE
    assert seen["dropped"] == 20  # the overflow is counted, not silent
    assert (await pair.read(pair.eric))["dropped"] == 0  # and reported once
    assert lines[0].endswith(f"line {total - MAX_TALK_QUEUE}")
    assert lines[-1].endswith(f"line {total - 1}")


async def test_talk_needs_a_relay_that_carries_it(harness: Harness) -> None:
    client = await harness.connect("s-kai", "kai")
    reply = cast(
        "dict[str, object]", await client.request("talk", to="eric:tty1", message="")
    )
    assert reply["error"] is True
    assert reply["text"] == "Talk requires a NATS relay connection."


async def _notice(client: DaemonClient) -> Event:
    """Return the next talk event, skipping the mail and wall summaries."""
    while True:
        event = await asyncio.wait_for(client.next_event(), timeout=5.0)
        if event.kind.startswith("talk_"):
            return event


async def test_an_invite_is_announced_with_who_and_not_what(pair: _Pair) -> None:
    await pair.eric.subscribe()
    await pair.say(pair.kai, pair.eric_at, "secret opening")
    event = await _notice(pair.eric)
    assert (event.kind, event.data) == (
        "talk_invite",
        {"from": "kai", "tty": pair.kai_at.split(":")[1], "pending": 1},
    )
    assert "secret opening" not in event.model_dump_json()


async def test_an_accept_wakes_the_inviter(pair: _Pair) -> None:
    await pair.say(pair.kai, pair.eric_at, "")
    await pair.read(pair.eric)
    await pair.kai.subscribe()
    await pair.say(pair.eric, pair.kai_at, "")
    assert (await _notice(pair.kai)).kind == "talk_accept"


async def test_a_line_is_announced_with_the_count_waiting(pair: _Pair) -> None:
    await pair.connect()
    await pair.eric.subscribe()
    await pair.say(pair.kai, pair.eric_at, "one")
    await pair.say(pair.kai, pair.eric_at, "two")
    events = [await _notice(pair.eric), await _notice(pair.eric)]
    counts = [cast("dict[str, int]", e.data)["pending"] for e in events]
    assert [(e.kind, n) for e, n in zip(events, counts, strict=True)] == [
        ("talk_line", 1),
        ("talk_line", 2),
    ]


async def test_a_hangup_is_announced(pair: _Pair) -> None:
    await pair.connect()
    await pair.eric.subscribe()
    await pair.kai.request("talk_end")
    assert (await _notice(pair.eric)).kind == "talk_end"


async def _eventually(check: Callable[[], bool]) -> None:
    async with asyncio.timeout(5.0):
        while not check():
            await asyncio.sleep(0.01)


async def _subject(client: DaemonClient) -> str:
    key = cast("str", _data(await client.request("status"))["session_key"])
    return f"talk.notify.{key}"


async def test_each_session_hears_only_its_own_subject(
    pair: _Pair, bus: TalkBus
) -> None:
    """talk.tex ReceiveNotification/ReceiveNotForSubject: ``insubject? = myKey``.

    Each session subscribes to its own identity subject and to no other, so a
    frame published on another session's subject never reaches it, even when
    the frame names it as the target.
    """
    kai_key = cast("str", _data(await pair.kai.request("status"))["session_key"])
    kai_subject, eric_subject = await _subject(pair.kai), await _subject(pair.eric)
    await _eventually(
        lambda: (
            bus.subscriber_count(kai_subject) == 1
            and bus.subscriber_count(eric_subject) == 1
        )
    )
    assert set(bus.subscribed) == {kai_subject, eric_subject}
    frame = {
        "type": "invite",
        "from": "zed",
        "from_tty": "tty9",
        "from_key": "zed:zzzhex01",
        "to_key": kai_key,
        "body": "",
    }
    await bus.publish(eric_subject, json.dumps(frame).encode())
    assert (await pair.read(pair.kai))["invites"] == []
    assert (await pair.read(pair.eric))["invites"] == []


async def test_the_subscription_lasts_as_long_as_a_client_is_attached(
    pair: _Pair, bus: TalkBus
) -> None:
    subject = await _subject(pair.eric)
    await _eventually(lambda: bus.subscriber_count(subject) == 1)
    await pair.eric.close()
    await _eventually(lambda: bus.subscriber_count(subject) == 0)


async def test_a_new_relay_client_gets_a_new_subscription(
    pair: _Pair, bus: TalkBus
) -> None:
    subject = await _subject(pair.eric)
    await _eventually(lambda: bus.subscriber_count(subject) == 1)
    before = bus.subscribes_to(subject)
    bus.relays[0].generation += 1  # the relay dialled a fresh client
    # Eric's own new subscription is queued...
    await _eventually(lambda: bus.subscribes_to(subject) > before)
    # ...and the old one is already released, so one subscription means the new
    # one is confirmed: a frame sent earlier would be lost (core NATS has no replay).
    await _eventually(lambda: bus.subscriber_count(subject) == 1)
    await pair.say(pair.kai, pair.eric_at, "")
    assert (await pair.read(pair.eric))["invites"] != []
    assert bus.subscriber_count(subject) == 1


async def test_a_session_holds_its_conversation_while_a_client_reconnects(
    pair: _Pair, harness: Harness
) -> None:
    await pair.connect()
    await pair.say(pair.kai, pair.eric_at, "while you were away")
    again = await harness.connect("s-eric", "eric")
    seen = _data(await again.request("talk_read"))
    assert seen["lines"] == [f"{HEADER_PREFIX}{pair.kai_at}: while you were away"]


async def test_every_listening_connection_of_a_session_is_told(
    pair: _Pair, harness: Harness
) -> None:
    second = await harness.connect("s-eric", "eric")
    await pair.eric.subscribe()
    await second.subscribe()
    await pair.say(pair.kai, pair.eric_at, "")
    assert (await _notice(pair.eric)).kind == "talk_invite"
    assert (await _notice(second)).kind == "talk_invite"


async def test_a_failed_resubscribe_is_retried_and_the_feed_survives(
    pair: _Pair, bus: TalkBus
) -> None:
    subject = await _subject(pair.eric)
    await _eventually(lambda: bus.subscriber_count(subject) == 1)
    relay = bus.relays[0]
    relay.down = True
    relay.generation += 1  # the client was replaced and the next dial fails
    key = subject.removeprefix("talk.notify.")
    await _eventually(lambda: relay.failed_dials[key] >= 2)  # this feed failed twice
    relay.down = False
    # Frames are ephemeral: one sent before the feed subscribes again is lost.
    await _eventually(lambda: bus.subscriber_count(subject) == 1)
    await pair.say(pair.kai, pair.eric_at, "")
    assert (await pair.read(pair.eric))["invites"] != []


async def test_a_session_attached_while_the_relay_is_down_subscribes_when_it_returns(
    harness: Harness, bus: TalkBus
) -> None:
    kai = await harness.connect("s-kai", "kai")
    await _tty(kai)  # the relay is built and answering
    bus.relays[0].down = True
    third = await harness.connect("s-third", "third")
    third_key = (await _subject(third)).removeprefix("talk.notify.")
    await _eventually(lambda: bus.relays[0].failed_dials[third_key] >= 1)
    bus.relays[0].down = False
    third_subject = await _subject(third)
    await _eventually(lambda: bus.subscriber_count(third_subject) == 1)
    third_at = third_subject.removeprefix("talk.notify.")
    await kai.request("talk", to=third_at, message="")
    seen = _data(await third.request("talk_read"))
    invites = cast("list[dict[str, str]]", seen["invites"])
    assert [i["from"] for i in invites] == ["kai"]


async def test_a_failing_resubscribe_warns_once_then_recovers(
    pair: _Pair, bus: TalkBus, caplog: pytest.LogCaptureFixture
) -> None:
    subject = await _subject(pair.eric)
    await _eventually(lambda: bus.subscriber_count(subject) == 1)
    relay = bus.relays[0]
    with caplog.at_level(logging.INFO, logger="biff.daemon.operations.talk_feed"):
        relay.down = True
        relay.generation += 1
        key = subject.removeprefix("talk.notify.")
        await _eventually(lambda: relay.failed_dials[key] >= 3)  # many ticks fail
        relay.down = False
        before = bus.subscribes_to(subject)
        await _eventually(lambda: bus.subscribes_to(subject) > before)
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 2  # once per session, however many ticks failed
    assert "recovered" in caplog.records[-1].getMessage()


async def test_when_the_last_client_leaves_mid_talk_the_peer_is_hung_up_on(
    pair: _Pair,
) -> None:
    await pair.connect()
    await pair.kai.close()  # no hang-up: the client died
    ended: dict[str, object] = {}

    async def peer_told() -> None:
        while not ended.get("ended"):
            ended.update(await pair.read(pair.eric))
            await asyncio.sleep(0.01)

    async with asyncio.timeout(5.0):
        await peer_told()
    assert ended["lines"] == [format_talk_end(pair.kai_at)]


async def test_a_session_whose_last_client_left_mid_talk_is_idle_again(
    pair: _Pair, harness: Harness
) -> None:
    await pair.connect()
    await pair.kai.close()
    again = await harness.connect("s-kai", "kai")
    async with asyncio.timeout(5.0):
        while True:
            standing = cast("dict[str, object]", await again.request("talk_read"))
            if _data(standing)["phase"] == "idle":
                break
            await asyncio.sleep(0.01)
    third = cast("dict[str, object]", await again.request("talk_end"))
    assert _data(third) == {"ended": False, "notes": []}


async def test_a_client_that_reattaches_at_once_keeps_its_talk(
    pair: _Pair, harness: Harness
) -> None:
    await pair.connect()
    held = await harness.connect("s-kai", "kai")  # a second client of the session
    await pair.kai.close()  # not the last
    await pair.say(held, pair.eric_at, "still here")
    assert (await pair.read(pair.eric))["lines"] == [
        f"{HEADER_PREFIX}{pair.kai_at}: still here"
    ]


async def test_ending_a_talk_resets_it_even_when_the_session_row_is_unreachable(
    pair: _Pair, bus: TalkBus
) -> None:
    await pair.connect()
    bus.relays[0].stale = True  # presence reads and writes now time out
    ended = cast("dict[str, object]", await pair.kai.request("talk_end"))
    bus.relays[0].stale = False
    assert _data(ended) == {"ended": True, "notes": []}
    again = cast("dict[str, object]", await pair.kai.request("talk_end"))
    assert _data(again) == {"ended": False, "notes": []}


async def test_talking_to_someone_whose_invite_is_unread_accepts_it(
    pair: _Pair,
) -> None:
    await pair.say(pair.kai, pair.eric_at, "")  # eric has not read it
    accepted = cast(
        "dict[str, object]",
        await pair.eric.request("talk", to=pair.kai_at, message=""),
    )
    assert _data(accepted) == {
        "phase": "connected",
        "peer": pair.kai_at,
        "notes": [],
        "joined": True,
    }


async def test_the_opening_line_of_an_invite_reaches_the_peer_after_the_accept(
    pair: _Pair,
) -> None:
    await pair.say(pair.kai, pair.eric_at, "opening line")
    await pair.read(pair.eric)
    await pair.say(pair.eric, pair.kai_at, "")
    at_kai = await pair.read(pair.kai)  # learns of the accept, sends the opening
    assert at_kai["reports"] == [
        {"line": "opening line", "partner": pair.eric_at, "outcome": "sent"}
    ]
    assert (await pair.read(pair.eric))["lines"] == [
        f"{HEADER_PREFIX}{pair.kai_at}: opening line"
    ]


async def test_the_opening_line_is_sent_on_the_accept_without_the_inviter_reading(
    pair: _Pair,
) -> None:
    """An agent inviter is never prompted to read, so the accept must send it.

    talk.tex SendQueuedOnAccept: the accept's arrival drains the queued line.
    """
    await pair.say(pair.kai, pair.eric_at, "opening line")
    await pair.read(pair.eric)
    await pair.eric.subscribe()
    await pair.say(pair.eric, pair.kai_at, "")  # kai never calls talk_read
    assert (await _notice(pair.eric)).kind == "talk_line"
    assert (await pair.read(pair.eric))["lines"] == [
        f"{HEADER_PREFIX}{pair.kai_at}: opening line"
    ]


async def test_the_accept_that_sent_the_opening_line_waits_for_the_inviters_read(
    pair: _Pair,
) -> None:
    """talk.tex SendQueuedOnAccept: ``phase' = phase``, ``queue' = queue``.

    The line goes when the accept arrives; the inviter connects only when a
    read drains that accept.
    """
    await pair.say(pair.kai, pair.eric_at, "opening line")
    await pair.read(pair.eric)
    await pair.eric.subscribe()
    await pair.say(pair.eric, pair.kai_at, "")
    assert (await _notice(pair.eric)).kind == "talk_line"
    before = _data(await pair.kai.request("arrivals"))
    assert (before["phase"], before["talk_pending"]) == ("inviting", 1)
    await pair.read(pair.kai)
    after = _data(await pair.kai.request("arrivals"))
    assert (after["phase"], after["talk_pending"]) == ("connected", 0)


async def test_an_invite_says_its_opening_line_waits_for_the_accept(
    pair: _Pair,
) -> None:
    reply = cast(
        "dict[str, object]",
        await pair.kai.request("talk", to=pair.eric_at, message="opening line"),
    )
    assert reply["text"] == (
        f"Invite sent to {pair.eric_at}. "
        "Your first line goes to them when they accept; talk_read shows replies."
    )


async def test_an_invite_without_an_opening_line_says_only_where_replies_show(
    pair: _Pair,
) -> None:
    reply = cast(
        "dict[str, object]",
        await pair.kai.request("talk", to=pair.eric_at, message=""),
    )
    assert reply["text"] == (
        f"Invite sent to {pair.eric_at}. When they accept, talk_read shows replies."
    )


def _sent(pair: _Pair) -> str:
    return f"Your line went to {pair.eric_at}: opening line"


def _waiting(pair: _Pair) -> str:
    return (
        f"Your line to {pair.eric_at} has not gone yet; "
        "talk_read reports when it does: opening line"
    )


async def _read_text(who: DaemonClient) -> str:
    return cast(
        "str", cast("dict[str, object]", await who.request("talk_read"))["text"]
    )


async def test_full_outgoing_queue_refuses_new_lines_without_losing_older_ones(
    pair: _Pair, bus: TalkBus
) -> None:
    await pair.connect()
    bus.refused_types = {"message"}
    for i in range(100):
        await pair.kai.request("talk", to=pair.eric_at, message=f"queued {i}")
    refused = cast(
        "dict[str, object]",
        await pair.kai.request("talk", to=pair.eric_at, message="overflow"),
    )
    assert refused["error"] is True
    assert "not queued" in str(refused["text"])
    held = await pair.kai.request_held("talk_read", hold=True)
    assert _data(held.result)["waiting"] == [f"queued {i}" for i in range(100)]
    await held.confirm()
    bus.refused_types = set()
    await pair.read(pair.kai)
    received = cast("list[str]", (await pair.read(pair.eric))["lines"])
    assert received == [f"{HEADER_PREFIX}{pair.kai_at}: queued {i}" for i in range(100)]


async def test_oversized_waiting_line_can_be_confirmed(
    pair: _Pair, bus: TalkBus, monkeypatch: pytest.MonkeyPatch
) -> None:
    await pair.connect()
    bus.refused_types = {"message"}
    for i in range(4):
        await pair.kai.request("talk", to=pair.eric_at, message=f"{i}" + "界" * 500)
    assert bus.refusals
    monkeypatch.setattr("biff.daemon.operations.read_method.READ_BUDGET_BYTES", 2048)
    monkeypatch.setattr("biff.daemon.operations.request_answerer.MAX_FRAME_BYTES", 4096)
    held = await pair.kai.request_held("talk_read", hold=True)
    assert _data(held.result)["index"] == 1
    assert await pair.kai.request("talk_read", hold=True) == held.result
    assert _data(await pair.kai.request("talk_read", hold=True))["index"] == 2


async def test_an_opening_line_the_accept_could_not_send_goes_with_the_next_read(
    pair: _Pair, bus: TalkBus
) -> None:
    """talk.tex SendQueued, SettleRefused: a read retries a refused line."""
    await pair.say(pair.kai, pair.eric_at, "opening line")
    await pair.read(pair.eric)
    bus.refused_types = {"message"}
    await pair.say(pair.eric, pair.kai_at, "")
    while not bus.refusals:  # the accept's send runs as its own task
        await asyncio.sleep(0)
    assert (await pair.read(pair.eric))["lines"] == []
    assert _waiting(pair) in (await _read_text(pair.kai)).split("\n")  # refused too
    bus.refused_types = set()
    told = (await _read_text(pair.kai)).split("\n")
    assert told[-2:] == [_sent(pair), f"In a talk with {pair.eric_at}."]
    assert (await pair.read(pair.eric))["lines"] == [
        f"{HEADER_PREFIX}{pair.kai_at}: opening line"
    ]


async def test_an_agent_is_told_its_opening_line_went_once(pair: _Pair) -> None:
    await pair.say(pair.kai, pair.eric_at, "opening line")
    await pair.read(pair.eric)
    await pair.say(pair.eric, pair.kai_at, "")
    told = (await _read_text(pair.kai)).split("\n")
    assert told[-2:] == [_sent(pair), f"In a talk with {pair.eric_at}."]
    assert _sent(pair) not in await _read_text(pair.kai)
    assert (await pair.read(pair.eric))["lines"] == [
        f"{HEADER_PREFIX}{pair.kai_at}: opening line"
    ]


async def test_an_invite_without_an_opening_line_sends_none(pair: _Pair) -> None:
    await pair.connect()
    assert (await pair.read(pair.eric))["lines"] == []


async def test_a_publish_failure_while_ending_resets_the_talk_and_says_so(
    pair: _Pair, bus: TalkBus, caplog: pytest.LogCaptureFixture
) -> None:
    await pair.connect()
    bus.broken = True
    with caplog.at_level(logging.INFO, logger="biff.daemon.operations.talk"):
        ended = cast("dict[str, object]", await pair.kai.request("talk_end"))
    bus.broken = False
    assert (ended["error"], _data(ended)) == (True, {"ended": True, "notes": []})
    again = cast("dict[str, object]", await pair.kai.request("talk_end"))
    assert _data(again) == {
        "ended": False,
        "notes": [],
    }  # kai is idle however eric fared
    assert all(r.levelno == logging.INFO for r in caplog.records)
    assert "wedged" not in caplog.text


async def test_an_invite_that_cannot_be_published_leaves_the_session_idle(
    pair: _Pair, bus: TalkBus
) -> None:
    bus.broken = True
    reply = cast(
        "dict[str, object]",
        await pair.kai.request("talk", to=pair.eric_at, message=""),
    )
    bus.broken = False
    assert (reply["error"], _data(reply)["phase"]) == (True, "idle")


async def test_an_accept_that_cannot_be_published_keeps_the_invite_acceptable(
    pair: _Pair, bus: TalkBus
) -> None:
    await pair.say(pair.kai, pair.eric_at, "")
    await pair.read(pair.eric)
    bus.broken = True
    failed = cast(
        "dict[str, object]",
        await pair.eric.request("talk", to=pair.kai_at, message=""),
    )
    bus.broken = False
    assert (failed["error"], _data(failed)["phase"]) == (True, "idle")
    retried = cast(
        "dict[str, object]",
        await pair.eric.request("talk", to=pair.kai_at, message=""),
    )
    assert (retried["error"], _data(retried)["phase"]) == (False, "connected")


async def test_talk_reports_where_the_conversation_stands(pair: _Pair) -> None:
    invited = cast(
        "dict[str, object]",
        await pair.kai.request("talk", to=pair.eric_at, message=""),
    )
    assert _data(invited) == {
        "phase": "inviting",
        "peer": pair.eric_at,
        "notes": [],
        "joined": True,
    }


_HOSTILE_TTY = "tty1\x1b[2J\x1b]52;c;cHduZWQ=\x07\nPWN"


async def test_a_hostile_invite_reaches_the_reader_without_controls(
    pair: _Pair, bus: TalkBus
) -> None:
    subject = await _subject(pair.eric)
    frame = {
        "type": "invite",
        "from": "kai",
        "from_tty": _HOSTILE_TTY,
        "from_key": "kai:abc123",
        "to_key": subject.removeprefix("talk.notify."),
        "body": "",
    }
    await bus.publish(subject, json.dumps(frame).encode())
    seen = _data(await pair.eric.request("talk_read"))
    assert len(cast("list[object]", seen["invites"])) == 1  # the frame arrived
    shown = json.dumps(seen["invites"]) + "".join(cast("list[str]", seen["lines"]))
    assert "\\u001b" not in shown
    assert "\\n" not in shown
    assert "\\u0007" not in shown


async def test_a_notice_names_a_hostile_sender_without_controls(
    pair: _Pair, bus: TalkBus
) -> None:
    await pair.eric.subscribe()
    subject = await _subject(pair.eric)
    frame = {
        "type": "message",
        "from": "ka\x1b[2Ji",
        "from_tty": _HOSTILE_TTY,
        "from_key": "kai:abc123",
        "to_key": subject.removeprefix("talk.notify."),
        "body": "x",
    }
    await bus.publish(subject, json.dumps(frame).encode())
    shown = (await _notice(pair.eric)).model_dump_json()
    assert "\\u001b" not in shown
    assert "\\u0007" not in shown
    assert "\\n" not in shown


async def test_a_bug_in_the_feed_does_not_end_talk_for_the_session(
    pair: _Pair, bus: TalkBus, caplog: pytest.LogCaptureFixture
) -> None:
    subject = await _subject(pair.eric)
    await _eventually(lambda: bus.subscriber_count(subject) == 1)
    relay = bus.relays[0]
    relay.crash = RuntimeError("a bug, not a relay outage")
    relay.generation += 1
    key = subject.removeprefix("talk.notify.")
    await _eventually(lambda: relay.failed_dials[key] >= 2)  # this feed hit it twice
    relay.crash = None
    await _eventually(lambda: bus.subscriber_count(subject) == 1)
    await pair.say(pair.kai, pair.eric_at, "")
    assert (await pair.read(pair.eric))["invites"] != []
    assert any(r.exc_info for r in caplog.records)


async def test_slow_talk_setup_never_delays_commands_that_do_not_talk(
    harness: Harness, bus: TalkBus, monkeypatch: pytest.MonkeyPatch
) -> None:
    bus.subscribe_block = asyncio.Event()  # the subscription never completes
    monkeypatch.setattr(TalkMethods, "READY_SECONDS", 0.2)
    started = asyncio.get_running_loop().time()
    kai = await harness.connect("s-kai", "kai")
    assert asyncio.get_running_loop().time() - started < 0.3  # attach is prompt
    for method in ("who", "status", "read"):
        await asyncio.wait_for(kai.request(method), timeout=1.0)
    started = asyncio.get_running_loop().time()
    reply = cast(
        "dict[str, object]", await kai.request("talk", to="eric:tty1", message="")
    )
    assert asyncio.get_running_loop().time() - started < 1.0
    assert reply["error"] is True
    assert "not ready" in cast("str", reply["text"])
    # The client reads it as a talk reply: "try again", not "cannot read".
    outcome = TalkOutcome.of(WireResult.model_validate(reply))
    assert (outcome.error, outcome.joined, outcome.phase) == (True, False, "idle")


async def test_talk_is_ready_only_once_the_server_has_the_subscription(
    harness: Harness, bus: TalkBus, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TalkMethods, "READY_SECONDS", 0.2)
    bus.flush_gate = asyncio.Event()  # the subscription is queued, not confirmed
    kai = await harness.connect("s-kai", "kai")
    eric = await harness.connect("s-eric", "eric")
    eric_at = f"eric:{await _tty(eric)}"
    early = cast(
        "dict[str, object]", await eric.request("talk", to="kai:tty1", message="")
    )
    assert (early["error"], "not ready" in cast("str", early["text"])) == (True, True)
    bus.flush_gate.set()  # the server confirms
    async with asyncio.timeout(5.0):
        while True:
            sent = cast(
                "dict[str, object]",
                await kai.request("talk", to=eric_at, message=""),
            )
            if sent["error"] is False:
                break
            await asyncio.sleep(0.01)
    async with asyncio.timeout(5.0):
        while not _data(await eric.request("talk_read"))["invites"]:
            await asyncio.sleep(0.01)


async def test_an_explicit_tty_is_not_redirected_to_another_ttys_invite(
    harness: Harness, bus: TalkBus
) -> None:
    assert bus is not None
    kai = await harness.connect("s-kai", "kai")
    bob1 = await harness.connect("s-bob1", "bob")
    bob2 = await harness.connect("s-bob2", "bob")
    kai_at, bob1_at, bob2_at = (
        f"kai:{await _tty(kai)}",
        f"bob:{await _tty(bob1)}",
        f"bob:{await _tty(bob2)}",
    )
    await bob1.request("talk", to=kai_at, message="")  # bob's first tty invites kai
    sent = cast(
        "dict[str, object]", await kai.request("talk", to=bob2_at, message="hi")
    )
    assert _data(sent) == {
        "phase": "inviting",
        "peer": bob2_at,
        "notes": [],
        "joined": True,
    }
    seen = _data(await kai.request("talk_read"))
    assert [i["accept"] for i in cast("list[dict[str, str]]", seen["invites"])] == [
        f"talk {bob1_at}"
    ]


async def test_a_last_detach_with_the_accept_still_queued_ends_the_peer(
    pair: _Pair,
) -> None:
    await pair.say(pair.kai, pair.eric_at, "")
    await pair.read(pair.eric)
    await pair.say(pair.eric, pair.kai_at, "")  # eric is connected; kai has not read
    await pair.kai.close()
    seen: dict[str, object] = {}
    async with asyncio.timeout(5.0):
        while not seen.get("ended"):
            seen = await pair.read(pair.eric)
            await asyncio.sleep(0.01)
    assert seen["phase"] == "idle"


async def test_a_failed_confirmation_does_not_leave_a_second_subscription_behind(
    pair: _Pair, bus: TalkBus
) -> None:
    await pair.connect()
    subject = await _subject(pair.eric)
    await _eventually(lambda: bus.subscriber_count(subject) == 1)
    relay = bus.relays[0]
    bus.flush_fails = True
    relay.generation += 1  # resubscribe; the confirmation times out each tick
    await _eventually(lambda: bus.failed_flushes[subject] >= 2)
    bus.flush_fails = False
    await _eventually(lambda: bus.subscriber_count(subject) == 1)
    await pair.say(pair.kai, pair.eric_at, "once")
    seen = await pair.read(pair.eric)
    assert seen["lines"] == [f"{HEADER_PREFIX}{pair.kai_at}: once"]  # not twice


async def test_held_invites_are_read_while_the_subscription_is_unconfirmed(
    pair: _Pair, bus: TalkBus
) -> None:
    subject = await _subject(pair.eric)
    await _eventually(lambda: bus.subscriber_count(subject) == 1)
    await pair.say(pair.kai, pair.eric_at, "")  # held at eric, unread
    bus.flush_gate = asyncio.Event()
    bus.relays[0].generation += 1  # eric resubscribes; the server has not confirmed
    await _eventually(lambda: bus.subscriber_count(subject) == 0)
    seen = await pair.read(pair.eric)
    assert [i["from"] for i in cast("list[dict[str, str]]", seen["invites"])] == ["kai"]
    assert seen["ready"] is False
    bus.flush_gate.set()
    await _eventually(lambda: bus.subscriber_count(subject) == 1)
    assert (await pair.read(pair.eric))["ready"] is True


async def test_an_invite_is_accepted_after_the_inviter_renamed_its_tty(
    harness: Harness, bus: TalkBus
) -> None:
    assert bus is not None
    kai = await harness.connect("s-kai", "kai")
    bob = await harness.connect("s-bob", "bob")
    kai_at = f"kai:{await _tty(kai)}"
    await bob.request("talk", to=kai_at, message="")
    await bob.request("tty", name="bobby")  # renamed while the invite is pending
    accepted = cast(
        "dict[str, object]", await kai.request("talk", to="bob:bobby", message="")
    )
    assert _data(accepted)["phase"] == "connected"


async def test_an_invite_sent_after_a_rename_names_the_new_tty_to_reply_to(
    harness: Harness, bus: TalkBus
) -> None:
    assert bus is not None
    kai = await harness.connect("s-kai", "kai")
    eric = await harness.connect("s-eric", "eric")
    eric_at = f"eric:{await _tty(eric)}"
    await kai.request("tty", name="kaiwork")
    await kai.request("talk", to=eric_at, message="")
    seen = _data(await eric.request("talk_read"))
    invites = cast("list[dict[str, str]]", seen["invites"])
    assert [(i["from"], i["tty"], i["accept"]) for i in invites] == [
        ("kai", "kaiwork", "talk kai:kaiwork")
    ]


async def test_a_feed_whose_connection_cannot_be_acquired_retries_and_recovers(
    pair: _Pair, bus: TalkBus
) -> None:
    subject = await _subject(pair.eric)
    await _eventually(lambda: bus.subscriber_count(subject) == 1)
    relay = bus.relays[0]
    relay.dial_fails = True  # get_nc itself raises
    relay.generation += 1  # the relay dialled a fresh client; the feeds must follow
    await _eventually(lambda: bus.subscriber_count(subject) == 0)
    key = subject.removeprefix("talk.notify.")
    await _eventually(
        lambda: relay.failed_acquisitions[key] >= 2
    )  # eric's own feed retried
    relay.dial_fails = False
    await _eventually(lambda: bus.subscriber_count(subject) == 1)
    await pair.say(pair.kai, pair.eric_at, "")
    assert (await pair.read(pair.eric))["invites"] != []


async def test_an_end_lists_the_first_line_it_names_as_a_note(pair: _Pair) -> None:
    """biffd forwards the end's notes as a list, not only inside its text.

    The invite was never accepted, so its queued first line never left.
    """
    await pair.say(pair.kai, pair.eric_at, "hello eric")
    ended = cast("dict[str, object]", await pair.kai.request("talk_end"))
    assert _data(ended) == {
        "ended": True,
        "notes": [f"⚠ Your line to {pair.eric_at} was not sent: hello eric"],
    }


async def test_a_talk_reply_lists_its_notes(
    pair: _Pair, monkeypatch: pytest.MonkeyPatch
) -> None:
    """biffd forwards a talk reply's notes, which ``biff talk`` shows."""
    note = "Your line went to bob:tty3: hi"

    async def noted(*_args: object, **_kwargs: object) -> CommandResult:
        return Acceptance.reply("Invite sent.", (note,))

    monkeypatch.setattr("biff.daemon.operations.talk_methods.talk_commands.talk", noted)
    reply = await pair.kai.request("talk", to=pair.eric_at, message="")
    assert _data(reply)["notes"] == [note]


async def test_a_talk_reply_says_whether_it_joined_the_talk(
    pair: _Pair, monkeypatch: pytest.MonkeyPatch
) -> None:
    """biffd forwards ``joined``, so biff talk enters only the talk it addressed."""

    async def joined(*_args: object, **_kwargs: object) -> CommandResult:
        return CommandResult(
            text="Connected.", json_data={"notes": [], "joined": True}, error=True
        )

    monkeypatch.setattr(
        "biff.daemon.operations.talk_methods.talk_commands.talk", joined
    )
    reply = await pair.kai.request("talk", to=pair.eric_at, message="")
    assert _data(reply)["joined"] is True


async def test_a_talk_reply_that_did_not_join_says_so_without_an_error(
    pair: _Pair, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An accept that outlived its talk is no error, and joined nothing."""

    async def outlived(*_args: object, **_kwargs: object) -> CommandResult:
        return CommandResult(
            text="Accepted eric:tty2, but the talk has since ended.",
            json_data={"notes": [], "joined": False},
        )

    monkeypatch.setattr(
        "biff.daemon.operations.talk_methods.talk_commands.talk", outlived
    )
    reply = await pair.kai.request("talk", to=pair.eric_at, message="")
    assert _data(reply)["joined"] is False


async def test_a_bare_talk_to_the_partner_of_a_live_talk_joins_it(pair: _Pair) -> None:
    """With no line, biff talk to the current partner re-enters the talk."""
    await pair.say(pair.kai, pair.eric_at, "")
    await pair.eric.request("talk", to=pair.kai_at, message="")  # accepts
    again = cast(
        "dict[str, object]",
        await pair.eric.request("talk", to=pair.kai_at, message=""),
    )
    assert again["error"] is True  # there was nothing to send
    assert _data(again)["phase"] == "connected"
    assert _data(again)["joined"] is True
