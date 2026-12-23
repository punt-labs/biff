"""Exercise two runs of one Devin session through the installed proxy."""

from __future__ import annotations

import asyncio
import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from biff.client.markers import write_wall_marker
from biff.relay import LocalRelay
from tests.test_daemon.conftest import Harness
from tests.test_devin_plugin import (
    _OTHER_TRACE,
    TRACEPARENT,
    _enabled,
    _run_hook,
    _stdio,
)
from tests.test_plugins.test_devin_reconnect import _private_home


@pytest.mark.skipif(shutil.which("mcp-proxy") is None, reason="requires mcp-proxy")
@pytest.mark.parametrize("late_prompt", [True, False])
@pytest.mark.parametrize("account", ["kai", "devin"])
async def test_late_end_cannot_close_a_resumed_devin_session(
    tmp_path: Path,
    account_key: str,
    daemon_harness: Harness,
    account: str,
    *,
    late_prompt: bool,
) -> None:
    home = _private_home(tmp_path, daemon_harness)
    root = _enabled(tmp_path / "workspace")
    session = "resumed-devin"

    async def hook(trace: str, event: str) -> str:
        result = await asyncio.to_thread(
            _run_hook,
            home,
            root,
            traceparent=trace,
            session_id=session,
            event=event,
            account_key=account_key,
        )
        assert not result.stderr, result.stderr
        assert "could not open" not in result.stdout
        return result.stdout

    handle = home / ".punt-labs/biff/sessions" / session / "handle"
    other_run = str(int(_OTHER_TRACE.split("-")[2], 16))
    owner = None
    if account != "devin":
        owner = await daemon_harness.connect(
            session, account, cwd=str(root), client="mcp", main_agent_id=other_run
        )
    before = daemon_harness.daemon.status().sessions
    write_wall_marker(
        str(root), "private wall text", datetime.now(UTC) + timedelta(hours=1)
    )
    startup = await hook(TRACEPARENT, "SessionStart")
    assert "private wall text" not in startup
    assert "Check /read" not in startup and "Call /tty" not in startup
    assert "permission" in startup
    assert ("unavailable" in startup) == (account != "devin")
    first = handle.read_text() if account == "devin" else None
    if first is None:
        assert not handle.exists()
        assert daemon_harness.daemon.status().sessions == before
    else:
        assert first.startswith("devin:")
    blocked = await asyncio.to_thread(
        _run_hook,
        home,
        root,
        event="PreToolUse",
        payload=json.dumps(
            {
                "session_id": session,
                "hook_event_name": "PreToolUse",
                "tool_name": "mcp__biff__read_messages",
            }
        ),
    )
    if account == "devin":
        assert "/biff:status" in startup
        assert not blocked.stdout
    else:
        assert "biff doctor" in startup
        assert json.loads(blocked.stdout)["decision"] == "block"
        refused = await asyncio.to_thread(_stdio, home, root)
        assert refused.returncode != 0 and not refused.stdout
        assert "mailbox unavailable" in refused.stderr
    assert await hook(_OTHER_TRACE, "SessionStart") == startup
    if account == "devin":
        stale = await asyncio.to_thread(_stdio, home, root)
        assert stale.returncode != 0 and "unexpected run" in stale.stderr
    assert (handle.read_text() if handle.exists() else None) == first
    sender = await daemon_harness.connect("sender", "eric", cwd=str(root))
    await sender.request("write", to=account, message="private letter")
    daemon_harness.unread_dir.mkdir(parents=True, exist_ok=True)
    (daemon_harness.unread_dir / f"{session}.polling").write_text("True")
    if late_prompt and first is not None:
        assert not await hook(TRACEPARENT, "UserPromptSubmit")
    await hook(TRACEPARENT, "SessionEnd")
    assert (handle.read_text() if handle.exists() else None) == first
    notice = await hook(_OTHER_TRACE, "UserPromptSubmit")
    assert "private letter" not in notice
    if account == "devin":
        assert "1 unread biff message" in notice
    else:
        assert "unread" not in notice
        assert "mailbox" in notice and "unavailable" in notice
        assert not (daemon_harness.unread_dir / f"{session}.nudged").exists()
    relay = LocalRelay(daemon_harness.factory.built[0])
    assert "private letter" in {m.body for m in await relay.fetch_user_inbox(account)}
    await hook(_OTHER_TRACE, "SessionEnd")
    assert not handle.exists()
    records = home / ".punt-labs/biff/devin"
    assert not list(records.iterdir())
    if account != "devin":
        assert owner is not None
        assert daemon_harness.daemon.status().sessions[0] == before[0]
        assert "kai:" in str(await owner.request("status"))
    else:
        (remaining,) = daemon_harness.daemon.status().sessions
        assert remaining.session_id == "sender"
