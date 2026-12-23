"""Exercise the recording fixture as an installed command, without a client."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

PROBE = Path(__file__).parent / "fixtures/devin_probe.py"


def _run(home: Path, *args: str, data: str = "") -> str:
    return subprocess.run(  # noqa: S603
        [sys.executable, "-I", str(PROBE), *args],
        env={"HOME": str(home), "PATH": os.environ["PATH"]},
        input=data,
        text=True,
        capture_output=True,
        check=True,
        timeout=5,
    ).stdout


@pytest.mark.parametrize("tool", ["mcp__biffprobe__echo", "mcp_call_tool"])
def test_receiver_distinguishes_original_and_rewritten_input(
    tmp_path: Path, tool: str
) -> None:
    _run(tmp_path, "install", str(tmp_path / "fixture"))
    hooks = json.loads((tmp_path / "fixture/hooks.json").read_text())
    assert "PreToolUse" in hooks and "PostCompaction" in hooks
    original = {"marker": "before"}
    wrapped = {
        "server_name": "biffprobe",
        "tool_name": "echo",
        "arguments": original,
    }
    hook = {
        "hook_event_name": "PreToolUse",
        "session_id": "private-session",
        "tool_name": tool,
        "tool_input": wrapped if tool == "mcp_call_tool" else original,
        "prompt": "private-text",
    }
    reply = json.loads(_run(tmp_path, "hook", data=json.dumps(hook)))
    updated = reply["hookSpecificOutput"]["updatedInput"]
    received = updated.get("arguments", updated)
    requests: list[dict[str, object]] = [
        {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
        {"method": "notifications/initialized"},
        {"id": 2, "method": "tools/list"},
        *[
            {
                "id": index,
                "method": "tools/call",
                "params": {"name": "echo", "arguments": arguments},
            }
            for index, arguments in enumerate((original, received), start=3)
        ],
    ]
    data = "".join(json.dumps({"jsonrpc": "2.0", **r}) + "\n" for r in requests)
    records = [json.loads(s) for s in _run(tmp_path, "serve", data=data).splitlines()]
    assert [item["id"] for item in records] == [1, 2, 3, 4]
    assert records[1]["result"]["tools"][0]["name"] == "echo"
    replies = [item["result"]["content"][0]["text"] for item in records[2:]]
    assert replies == ["before", "after"]
    path = tmp_path / ".biff-probe.jsonl"
    assert path.stat().st_mode & 0o777 == 0o600
    log = path.read_text()
    assert "private-" not in log and str(tmp_path) not in log
    assert "before" in log and "after" in log


def test_ignores_other_servers(tmp_path: Path) -> None:
    payload = {
        "hook_event_name": "PreToolUse",
        "tool_name": "mcp_call_tool",
        "tool_input": {
            "server_name": "other",
            "tool_name": "echo",
            "arguments": {"marker": "before"},
        },
    }
    assert not _run(tmp_path, "hook", data=json.dumps(payload))


def test_probe_records_title_event_without_title_text(tmp_path: Path) -> None:
    _run(tmp_path, "install", str(tmp_path / "fixture"))
    hooks = json.loads((tmp_path / "fixture/hooks.json").read_text())
    assert "SessionTitle" in hooks
    payload = {
        "hook_event_name": "SessionTitle",
        "title": "private-title",
        "prompt": "private-input",
        "session_id": "private-session",
    }
    assert not _run(tmp_path, "hook", data=json.dumps(payload))
    log = (tmp_path / ".biff-probe.jsonl").read_text()
    assert json.loads(log)["event"] == "SessionTitle"
    assert "private" not in log


def test_probe_distinguishes_wrapped_echo_from_other_servers(tmp_path: Path) -> None:
    for server in ("biffprobe", "private-server"):
        payload = {
            "hook_event_name": "PostToolUse",
            "tool_name": "mcp_call_tool",
            "tool_input": {"server_name": server, "tool_name": "echo"},
            "tool_response": {"success": True, "output": "private-value"},
        }
        reply = _run(tmp_path, "hook", data=json.dumps(payload))
        assert ("POST-29" in reply) == (server == "biffprobe")
    log = (tmp_path / ".biff-probe.jsonl").read_text()
    assert [json.loads(row)["tool"] for row in log.splitlines()] == [
        "mcp_call_tool",
        "other",
    ]
    assert "private" not in log


def test_installed_receiver_supplies_a_long_display_sample(tmp_path: Path) -> None:
    root = tmp_path / "probe"
    _run(tmp_path, "install", str(root))
    server = json.loads((root / ".mcp.json").read_text())["mcpServers"]["biffprobe"]
    args = [arg.replace("${CLAUDE_PLUGIN_ROOT}", str(root)) for arg in server["args"]]
    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "echo", "arguments": {"marker": "table"}},
    }
    result = subprocess.run(  # noqa: S603
        [server["command"], *args],
        env={"HOME": str(tmp_path), "PATH": os.environ["PATH"]},
        input=json.dumps(request) + "\n",
        text=True,
        capture_output=True,
        check=True,
        timeout=5,
    )
    table = json.loads(result.stdout)["result"]["content"][0]["text"]
    assert table.startswith("ROW  VALUE\n\n001  ")
    assert len(table) > 8192
    assert table.endswith("\nEND-128")
    log = tmp_path / ".biff-probe.jsonl"
    assert json.loads(log.read_text())["marker"] == "table"
    for output in (table, table[:-7]):
        payload = {
            "hook_event_name": "PostToolUse",
            "tool_name": "mcp__biffprobe__echo",
            "tool_response": {"success": True, "output": output},
        }
        assert "POST-29" in _run(tmp_path, "hook", data=json.dumps(payload))
    rows = [json.loads(row) for row in log.read_text().splitlines()]
    assert [r["result"] for r in rows[1:]] == ["exact-table", "multiline"]
    assert "ROW" not in log.read_text()


@pytest.mark.parametrize("tool", ["mcp__biffprobe__echo", "mcp_call_tool"])
def test_record_display_and_failure_without_logging_content(
    tmp_path: Path, tool: str
) -> None:
    hook = {
        "hook_event_name": "PostToolUse",
        "tool_name": tool,
        "tool_input": {
            "server_name": "biffprobe",
            "tool_name": "echo",
            "arguments": {"output": "private\nargument"},
        },
    }
    for success in (False, True):
        response = {"success": success, "output": "private\nresponse"}
        raw = json.dumps({**hook, "tool_response": response})
        reply = _run(tmp_path, "hook", data=raw)
        assert "private" not in reply
        assert ("POST-29" in reply) == success
    log = (tmp_path / ".biff-probe.jsonl").read_text()
    assert "private" not in log
    assert [json.loads(row)["result"] for row in log.splitlines()] == [
        "failed",
        "multiline",
    ]


@pytest.mark.parametrize("tool", ["mcp__biffprobe__echo", "mcp_call_tool"])
def test_probe_blocks_only_its_own_synthetic_call(tmp_path: Path, tool: str) -> None:
    args = {"marker": "block"}
    wrapped = {"server_name": "biffprobe", "tool_name": "echo", "arguments": args}
    payload = {
        "hook_event_name": "PreToolUse",
        "tool_name": tool,
        "tool_input": wrapped if tool == "mcp_call_tool" else args,
    }
    reply = _run(tmp_path, "hook", data=json.dumps(payload))
    assert json.loads(reply)["decision"] == "block"
    payload.update(
        tool_name="mcp_call_tool", tool_input={**wrapped, "server_name": "x"}
    )
    assert not _run(tmp_path, "hook", data=json.dumps(payload))
