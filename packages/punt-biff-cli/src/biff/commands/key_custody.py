"""What ``biff key`` needs from the place keys are kept."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from biff.wire.nostr_attest import OwnerAttestation

__all__ = ["KeyCustody"]


class KeyCustody(Protocol):
    """Creates keys and releases them according to who is asking."""

    @property
    def agent_vault_label(self) -> str:
        """Name the vault that holds agent keys, for a message to the user."""
        ...

    def init_owner(self, handle: str) -> bytes:
        """Create *handle*'s owner key and return its public key."""
        ...

    def owner_pubkey(self, handle: str) -> bytes:
        """Return the public key recorded when *handle*'s owner key was created."""
        ...

    def agent_pubkey(self, handle: str) -> bytes:
        """Return the agent's public key, creating its key on first use."""
        ...

    def existing_agent_pubkey(self, handle: str) -> bytes | None:
        """Return the agent's public key, or ``None`` when it has no key.

        ``None`` is the answer, not a failure: whether an agent has a key yet is
        what the caller asks.
        """
        ...

    def attest(
        self, owner: str, agent_pubkey: bytes, *, lifetime_seconds: int, now: int
    ) -> OwnerAttestation:
        """Sign *agent_pubkey* as *owner*; the owner must be present."""
        ...
