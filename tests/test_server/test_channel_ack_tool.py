"""``channel_ack`` as the tool biffd answers: a failed acknowledgement says so."""

from __future__ import annotations

from biff.server.daemon_channel_tools import DaemonChannelAck
from tests._daemon_rig import DaemonCaller, DaemonRig, kai, rig

__all__ = ["kai", "rig"]


async def test_an_acknowledgement_that_cannot_be_sent_says_so(
    rig: DaemonRig, kai: DaemonCaller
) -> None:
    # ``channel_ack`` is registered only while channel mode serves.
    DaemonChannelAck(kai.server, kai.state, rig.links[0]).register()
    await kai.call("who")  # attaches the session

    reply = await kai.call("channel_ack", token="0" * 32)

    assert "not confirmed" in reply
    assert "not sent" in reply
    assert "biff channel live" not in reply
