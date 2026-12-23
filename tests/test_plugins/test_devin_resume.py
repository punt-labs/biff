"""Exercise two runs of one Devin session through the installed proxy."""

from __future__ import annotations

import asyncio
import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from biff.client.markers import write_wall_marker
from biff.wire.run_dir import RunDir
from tests.test_daemon.conftest import Harness
from tests.test_devin_plugin import (
    _OTHER_TRACE,
    TRACEPARENT,
    _enabled,
    _run_hook,
    _stdio,
)


@pytest.mark.skipif(shutil.which("mcp-proxy") is None, reason="requires mcp-proxy")
@pytest.mark.parametrize("late_prompt", [True, False])
@pytest.mark.parametrize("account", ["kai", "devin"])
async def test_late_end_cannot_close_a_resumed_devin_session(
    tmp_path: Path, daemon_harness: Harness, account: str, *, late_prompt: bool
) -> None:
    home = tmp_path / "home"
    assert home == Path.home()
    for directory in (home, home / ".punt-labs", home / ".punt-labs/biff"):
        directory.mkdir(exist_ok=True, mode=0o700)
        directory.chmod(0o700)
    run = RunDir.default().path
    run.mkdir(mode=0o700)
    for source in (daemon_harness.run_dir.token_path, daemon_harness.run_dir.port_path):
        (run / source.name).hardlink_to(source)
    root = _enabled(tmp_path / "workspace")
    session = "resumed-devin"

    async def hook(trace: str, event: str) -> str:
        result = await asyncio.to_thread(
            _run_hook, home, root, traceparent=trace, session_id=session, event=event
        )
        assert not result.stderr, result.stderr
        assert "could not open" not in result.stdout
        return result.stdout

    handle = home / ".punt-labs/biff/sessions" / session / "handle"
    if account == "devin":
        await daemon_harness.connect(
            session, account, cwd=str(root), client="mcp", main_agent_id=""
        )
    write_wall_marker(
        str(root), "private wall text", datetime.now(UTC) + timedelta(hours=1)
    )
    startup = await hook(TRACEPARENT, "SessionStart")
    assert "private wall text" not in startup
    assert "Check /read" not in startup and "Call /tty" not in startup
    assert "permission" in startup
    assert ("unavailable" in startup) == (account != "devin")
    first = handle.read_text()
    assert first.startswith(f"{account}:")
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
    assert handle.read_text() == first
    sender = await daemon_harness.connect("sender", "eric", cwd=str(root))
    await sender.request("write", to=account, message="private letter")
    (daemon_harness.unread_dir / f"{session}.polling").write_text("True")
    if late_prompt:
        assert not await hook(TRACEPARENT, "UserPromptSubmit")
    await hook(TRACEPARENT, "SessionEnd")
    assert handle.read_text() == first
    notice = await hook(_OTHER_TRACE, "UserPromptSubmit")
    assert "private letter" not in notice
    if account == "devin":
        assert "1 unread biff message" in notice
    else:
        assert "unread" not in notice
        assert "mailbox" in notice and "unavailable" in notice
        assert not (daemon_harness.unread_dir / f"{session}.nudged").exists()
    sibling = await daemon_harness.connect("sibling", account, cwd=str(root))
    assert "private letter" in str(await sibling.request("read"))
    await hook(_OTHER_TRACE, "SessionEnd")
    assert not handle.exists()
