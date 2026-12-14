"""The start-up warning names causes it knows and only possibilities it does not."""

from __future__ import annotations

from biff.plugins.claude_code.channel_gates import ClosedGate
from biff.plugins.claude_code.poll_command import PollCommand
from biff.plugins.claude_code.warning_wording import WarningWording

_WORDING = WarningWording(PollCommand.for_env({}))


def test_nothing_closed_says_nothing() -> None:
    assert _WORDING.render([], user=False) is None


def test_a_known_gate_states_the_cause_and_the_fix() -> None:
    text = _WORDING.render(
        [ClosedGate(reason="telemetry off", fix="unset it")], user=False
    )
    assert text is not None
    assert "channels are not live" in text
    assert "telemetry off" in text
    assert text.endswith("unset it")


def test_only_unknown_gates_say_channels_may_be_off() -> None:
    gate = ClosedGate(reason="policy unreadable", fix="", unknown=True)
    text = _WORDING.render([gate], user=False)
    assert text is not None
    assert "channels may not be live" in text


def test_the_user_is_not_told_of_a_gate_they_cannot_act_on() -> None:
    gate = ClosedGate(reason="server policy", fix="", notify_user=False, unknown=True)
    assert _WORDING.render([gate], user=True) is None
    assert _WORDING.render([gate], user=False) is not None
