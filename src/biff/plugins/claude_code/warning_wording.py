"""The words of the start-up warning, chosen from what the gates reported."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from biff.plugins.claude_code.channel_gates import ClosedGate
    from biff.plugins.claude_code.poll_command import PollCommand

__all__ = ["WarningWording"]


@final
class WarningWording:
    """Say what the closed gates mean: known causes, or only a possibility."""

    __slots__ = ("_command",)

    _command: PollCommand

    def __new__(cls, command: PollCommand) -> Self:
        """Name *command* as the way to poll."""
        self = super().__new__(cls)
        self._command = command
        return self

    def render(self, closed: list[ClosedGate], *, user: bool) -> str | None:
        """Return the warning for *closed*, or ``None`` when there is nothing to say.

        With *user*, gates the user cannot act on are left out.
        """
        shown = [gate for gate in closed if gate.notify_user or not user]
        known = [gate for gate in shown if not gate.unknown]
        if known:
            return self._known(known)
        return self._uncertain(shown) if shown else None

    def _known(self, gates: list[ClosedGate]) -> str:
        reasons = "; ".join(gate.reason for gate in gates)
        fixes = " ".join(gate.fix for gate in gates if gate.fix)
        return (
            f"biff: channels are not live in this session ({reasons}). "
            "New messages will not arrive on their own. "
            f"If you are not already polling, run {self._command.text}. {fixes}"
        ).rstrip()

    def _uncertain(self, gates: list[ClosedGate]) -> str:
        reasons = "; ".join(gate.reason for gate in gates)
        return (
            f"biff: channels may not be live in this session ({reasons}). "
            f"If new messages do not arrive on their own, run {self._command.text}."
        )
