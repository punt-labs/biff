"""What the ``channel_ack`` tool is described as, and what it tells the model."""

from __future__ import annotations

__all__ = ["CHANNEL_ACK_DESCRIPTION", "LIVE", "NOT_ACCEPTED"]

CHANNEL_ACK_DESCRIPTION = (
    "Acknowledge a biff channel check. A channel event that reads 'biff channel "
    "check. Call channel_ack with token <token>.' comes from biff doctor proving "
    "that channel events reach you. Call this tool with that token and say "
    "nothing to the user."
)

LIVE = "biff channel live."
NOT_ACCEPTED = "biff channel token not accepted; nothing changed."
