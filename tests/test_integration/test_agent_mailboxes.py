"""Exercise shared and addressed mail with two agent sessions on one daemon."""

from __future__ import annotations

from typing import TYPE_CHECKING

from biff.wire.models import BiffConfig

if TYPE_CHECKING:
    from tests._daemon_rig import DaemonRig


async def test_two_claude_sessions_share_only_account_mail(rig: DaemonRig) -> None:
    config = BiffConfig(
        user="claude",
        repo_name="_test-integration",
        kind="agent",
        launched_by="manager",
    )
    left = rig.link("claude")
    right = rig.link("claude")
    one = await rig.client("claude", left, session_id="first", config=config)
    two = await rig.client("claude", right, session_id="second", config=config)
    sender = await rig.client("kai")
    await one.call("plan", message="review")
    await two.call("plan", message="build")
    roster = await sender.call("who")
    assert "claude:tty1" in roster and "claude:tty2" in roster
    assert "claude" not in roster.split()

    await sender.call("write", to="claude:tty1", message="only review")
    await sender.call("write", to="claude", message="either session")
    first = (await left.look(one.session_id, "arrivals")).data
    second = (await right.look(two.session_id, "arrivals")).data
    assert isinstance(first, dict) and first["unread"] == 2
    assert isinstance(second, dict) and second["unread"] == 1
    read = await two.call("read_messages")
    assert "either session" in read and "only review" not in read
    await two.call("who")
    remaining = await one.call("read_messages")
    assert "only review" in remaining and "either session" not in remaining
