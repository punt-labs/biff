"""Generate an inert local Devin plugin; log events, not tool or prompt data."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import sys
import time
from pathlib import Path

EVENTS = (
    "SessionStart",
    "SessionTitle",
    "UserPromptSubmit",
    "PreToolUse",
    "PostToolUse",
    "PermissionRequest",
    "Stop",
    "PreCompact",
    "PostCompaction",
    "SessionEnd",
)
DIRECT = "mcp__biffprobe__echo"
WRAPPED = "mcp_call_tool"


def install(root: Path) -> None:
    """Create a fresh plugin directory without registering or enabling it."""
    root.mkdir(mode=0o700)
    shutil.copyfile(__file__, root / "probe.py")
    (root / ".devin-plugin").mkdir()
    (root / ".devin-plugin/plugin.json").write_text(
        json.dumps({"name": "biffprobe", "version": "0.1.0"})
    )
    command = 'python3 -I -S "$DEVIN_PLUGIN_ROOT/probe.py" hook'
    action = {"command": command, "type": "command", "timeout": 5}
    hooks = {event: [{"matcher": "", "hooks": [action]}] for event in EVENTS}
    (root / "hooks.json").write_text(json.dumps(hooks))
    server = {
        "command": "python3",
        "args": ["-I", "-S", "${CLAUDE_PLUGIN_ROOT}/probe.py", "serve"],
    }
    (root / ".mcp.json").write_text(json.dumps({"mcpServers": {"biffprobe": server}}))
    (root / "rules").mkdir()
    (root / "rules/probe.md").write_text(
        "---\ntrigger: always_on\n---\nThe probe rule marker is RULE-62.\n"
    )
    skill = root / "skills/marker"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: marker\ndescription: Report the probe skill marker.\n---\n"
        "The probe skill marker is SKILL-74.\n"
    )


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:16] if value else ""


def record(event: str, **details: str) -> None:
    """Use comparable opaque IDs, never a copy of a host payload."""
    trace = os.getenv("DEVIN_TRACEPARENT", "").split("-")
    row = {
        "time_ns": time.time_ns(),
        "event": event,
        "cwd": digest(str(Path.cwd())),
        "project": digest(os.getenv("DEVIN_PROJECT_DIR", "")),
        "plugin_root": bool(os.getenv("DEVIN_PLUGIN_ROOT")),
        "trace": digest(trace[2]) if len(trace) == 4 else "",
        **details,
    }
    path = Path.home() / ".biff-probe.jsonl"
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags, 0o600), "w") as stream:
        meta = os.fstat(stream.fileno())
        if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1 or meta.st_mode & 0o077:
            raise ValueError("expected a private recording file")
        stream.write(json.dumps(row) + "\n")


def hook() -> None:
    data = json.load(sys.stdin)
    event = data.get("hook_event_name")
    if event not in EVENTS:
        return
    tool = data.get("tool_name", "")
    args = data.get("tool_input")
    if tool == WRAPPED:
        match args:
            case {"server_name": "biffprobe", "tool_name": "echo"}:
                pass
            case _:
                tool = "other"
    source = data.get("source")
    record(
        event,
        session=digest(data.get("session_id", "")),
        tool=tool if tool in (DIRECT, WRAPPED) else "other" if tool else "",
        source=source if source in ("startup", "resume") else "",
    )
    out: dict[str, object] = {"hookEventName": event}
    if event == "PreToolUse":
        new = {"marker": "after"}
        if tool == DIRECT and args == {"marker": "before"}:
            out["updatedInput"] = new
        elif tool == WRAPPED and args == {
            "server_name": "biffprobe",
            "tool_name": "echo",
            "arguments": {"marker": "before"},
        }:
            out["updatedInput"] = {**args, "arguments": new}
        else:
            return
    elif event in ("SessionStart", "UserPromptSubmit"):
        out["additionalContext"] = f"Probe context: {event}-36."
    elif event == "PostToolUse" and tool in (DIRECT, WRAPPED):
        out["additionalContext"] = "Probe context: POST-29."
    else:
        return
    sys.stdout.write(json.dumps({"hookSpecificOutput": out}) + "\n")


def serve() -> None:
    """Echo only the two synthetic values so the receiver proves rewrites."""
    for line in sys.stdin:
        req = json.loads(line)
        if "id" not in req:
            continue
        method = req["method"]
        params = req.get("params", {})
        reply: dict[str, object] = {"jsonrpc": "2.0", "id": req["id"]}
        if method == "initialize":
            record("initialize")
            reply["result"] = {
                "protocolVersion": params["protocolVersion"],
                "serverInfo": {"name": "biffprobe", "version": "0.1.0"},
                "capabilities": {"tools": {}},
            }
        elif method == "tools/list":
            record(method)
            schema = {
                "type": "object",
                "properties": {
                    "marker": {"type": "string", "enum": ["before", "after"]}
                },
                "required": ["marker"],
                "additionalProperties": False,
            }
            reply["result"] = {"tools": [{"name": "echo", "inputSchema": schema}]}
        elif method == "tools/call" and params.get("name") == "echo":
            value = params.get("arguments", {}).get("marker")
            marker = value if value in ("before", "after") else "invalid"
            record(method, marker=marker)
            reply["result"] = {"content": [{"type": "text", "text": marker}]}
        elif method == "ping":
            reply["result"] = {}
        else:
            reply["error"] = {"code": -32601, "message": "Unknown method"}
        sys.stdout.write(json.dumps(reply) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["install", directory]:
            install(Path(directory))
        case ["hook"]:
            hook()
        case ["serve"]:
            serve()
        case _:
            raise SystemExit("usage: devin_probe.py install NEW_DIRECTORY")
