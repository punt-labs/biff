"""Every reader of the enablement markers inside one tool call shares one reading."""

from __future__ import annotations

from pathlib import Path

from biff.server.daemon_channel_tools import DaemonChannelAck
from biff.server.dormant_guard import DISABLED_NOTICE
from biff.testing.caller import caller_for
from tests._daemon_rig import DaemonCaller, DaemonRig, rig

_ON = True
_OFF = False

__all__ = ["rig"]


class _Sequence:
    """A markers reader that answers from *answers*, then repeats the last one."""

    def __init__(self, *answers: bool) -> None:
        self._answers = list(answers)

    def answer(self, *answers: bool) -> None:
        """Replace the answers still to give."""
        self._answers = list(answers)

    def __call__(self) -> bool:
        if len(self._answers) > 1:
            return self._answers.pop(0)
        return self._answers[0]


async def _client(rig: DaemonRig, root: Path, markers: _Sequence) -> DaemonCaller:
    return await rig.unbound_client("kai", "_test-one", repo_root=root, markers=markers)


async def test_a_call_enabled_when_it_began_is_not_refused_by_a_later_toggle(
    rig: DaemonRig, tmp_path: Path
) -> None:
    kai = await _client(rig, tmp_path, _Sequence(_ON, _OFF))

    result = await kai.client.call_tool("who", {"_caller": caller_for("sess-1")})

    assert DISABLED_NOTICE not in str(result)


async def test_a_call_disabled_when_it_began_does_not_run_after_a_later_toggle(
    rig: DaemonRig, tmp_path: Path
) -> None:
    kai = await _client(rig, tmp_path, _Sequence(_OFF, _ON))

    result = await kai.client.call_tool("who", {"_caller": caller_for("sess-1")})

    assert DISABLED_NOTICE in str(result)


async def test_channel_ack_follows_the_reading_the_call_began_with(
    rig: DaemonRig, tmp_path: Path
) -> None:
    """Enabled for the guards before it: the tool's own guard must agree."""
    markers = _Sequence(_ON)
    kai = await _client(rig, tmp_path, markers)
    # ``channel_ack`` is registered only while channel mode serves.
    DaemonChannelAck(kai.server, kai.state, rig.links[0]).register()
    await kai.call("who")  # attaches the session
    markers.answer(_ON, _ON, _OFF)

    reply = await kai.call("channel_ack", token="0" * 32)

    assert DISABLED_NOTICE not in reply
