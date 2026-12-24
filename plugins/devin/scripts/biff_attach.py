"""Select Devin with the installed Biff client before the proxy joins the run."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from biff.client.connection import DaemonClient
from biff.client.errors import DaemonError
from biff.client.identity import ClientIdentity
from biff.wire.identity import resolve_mcp_identity
from biff.wire.run_dir import RunDir
from biff.wire.session_routing import SessionRouting


async def attach(session: str, run: str) -> None:
    root = Path.cwd()
    routing = SessionRouting(session)
    # Like OpenCode, never register a human account as an agent. This is a
    # configuration check, not a grant of access to the mailbox.
    identity = root / ".punt-labs/ethos/identities/devin.yaml"
    if identity.resolve() != identity or not identity.is_file():
        raise SystemExit(2)
    if resolve_mcp_identity(root, "devin")[2] != "agent":
        raise SystemExit(2)
    expected = routing.session_key("devin")
    try:
        caller = ClientIdentity(
            client="plugin",
            user="devin",
            session_id=session,
            main_agent_id=run,
            cwd=str(root),
            expected_session_key=expected,
        )
    except TypeError as exc:
        # The installed client rejected the request before any connection.
        raise SystemExit(4) from exc
    client = await DaemonClient.connect(run_dir=RunDir.default(), identity=caller)
    # Biff retains the session, not the connection. The HTTP start hook
    # confirms the same account, run and checkout and issues the MCP reference.
    await client.close()


if __name__ == "__main__":
    try:
        asyncio.run(attach(*sys.argv[1:]))
    except DaemonError as exc:
        raise SystemExit(3) from exc
