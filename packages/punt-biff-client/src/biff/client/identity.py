"""Who a client of biffd is and where it runs: the caller facts of a hello."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Literal

from biff.client.environment import ClientEnvironment
from biff.wire.frame_client import ClientType, Hello

__all__ = ["ClientIdentity"]


@dataclass(frozen=True)
class ClientIdentity:
    """Who a client is and where it runs: the caller facts of a hello."""

    client: ClientType
    session_id: str
    cwd: str
    main_agent_id: str = ""
    user: str = ""
    ends: bool = False
    expected_session_key: str | None = None
    current_run_only: Literal[True] | None = None
    account_proof: str | None = field(default=None, repr=False)
    rollback_proof: str | None = field(default=None, repr=False)

    def hello(self, mac: str) -> Hello:
        """Return the hello that carries *mac* and these caller facts.

        Raises:
            ValueError: A caller fact is not one a hello accepts.
        """
        return Hello(
            mac=mac,
            client=self.client,
            session_id=self.session_id,
            main_agent_id=self.main_agent_id,
            cwd=self.cwd,
            user=ClientEnvironment.user(self.user, os.environ),
            account_proof=self.account_proof,
            rollback_proof=self.rollback_proof,
            ends=self.ends,
            expected_session_key=self.expected_session_key,
            current_run_only=self.current_run_only,
            relay=ClientEnvironment.relay_seed(os.environ).to_wire(),
        )
