"""Exercise the HTTP hook operations and the plugin's proxy arguments."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
from datetime import timedelta
from pathlib import Path

import pytest

from biff.claude_code.daemon_hooks import run_hook
from biff.client.session_handle import SessionHandleStore
from biff.relay import LocalRelay
from biff.wire.run_dir import RunDir
from biff.wire.session_routing import SessionRouting
from biff.wire.unread import as_str_dict
from tests.test_daemon.conftest import Harness
from tests.test_daemon.talk_bus import TalkBus, TalkBusRelay
from tests.test_plugins.hook_proxy import proxy_path
from tests.test_session_init_hook import _HOOKS, _repo


async def test_lifecycle_preserves_the_resumed_run(
    checkout: Path,
    daemon_harness: Harness,
) -> None:
    handles = SessionHandleStore(Path.home() / ".punt-labs/biff/sessions")
    routing = SessionRouting("test-session")
    start: dict[str, object] = {
        "cwd": str(checkout),
        "session_id": routing.session_id,
        "claude_pid": "11",
    }
    resume = {**start, "claude_pid": "22"}
    run = RunDir.default().path
    run.parent.mkdir(parents=True, exist_ok=True)
    run.symlink_to(daemon_harness.run_dir.path)
    output = await run_hook("session-start", start)
    assert "could not open" not in output
    assert handles.read_run(routing) == "11"
    assert '"deny"' in await run_hook("pre-tool-use", start)
    await run_hook("session-resume", resume)
    await run_hook("session-end", start)
    assert handles.read_run(routing) == "22"
    await run_hook("session-end", resume)
    assert handles.read(routing) is None


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    repo, markers = _repo(tmp_path)
    (markers / "enabled").touch()
    return repo


@pytest.mark.parametrize("expected", [None, "", 42, "devin:wrong", "different"])
async def test_refused_start_never_registers_the_default_account(
    checkout: Path, daemon_harness: Harness, expected: object
) -> None:
    run = RunDir.default().path
    run.parent.mkdir(parents=True, exist_ok=True)
    run.symlink_to(daemon_harness.run_dir.path)
    routing = SessionRouting("wrong-account")
    payload: dict[str, object] = {
        "cwd": str(checkout),
        "session_id": routing.session_id,
        "claude_pid": "11",
        "expected_session_key": (
            routing.session_key("devin") if expected == "different" else expected
        ),
    }
    result = await run_hook("session-start", payload)
    assert json.loads(result) == {"registered": False}
    assert not daemon_harness.daemon.status().sessions
    assert not daemon_harness.factory.built
    assert not routing.unread_path(daemon_harness.unread_dir).exists()
    assert not (run.parent / "sessions" / routing.session_id).exists()


@pytest.mark.parametrize("event", ["session-start", "session-resume", "session-end"])
@pytest.mark.parametrize("mismatch", ["account", "checkout", "missing-run"])
async def test_wrong_hook_cannot_replace_or_end_a_live_run(
    checkout: Path, daemon_harness: Harness, event: str, mismatch: str
) -> None:
    run = RunDir.default().path
    run.parent.mkdir(parents=True, exist_ok=True)
    run.symlink_to(daemon_harness.run_dir.path)
    routing = SessionRouting("active")
    # Both paths have the same basename and resolve to the same test relay.
    other = checkout.parent / "other" / checkout.name
    other.mkdir(parents=True)
    held = other if mismatch == "checkout" else checkout
    owner = await daemon_harness.connect(
        routing.session_id, "claude", cwd=str(held), client="mcp", main_agent_id="11"
    )
    before = daemon_harness.daemon.status().sessions
    payload: dict[str, object] = {
        "cwd": str(checkout),
        "session_id": routing.session_id,
        "claude_pid": "11" if event == "session-end" else "22",
        "expected_session_key": routing.session_key(
            "kai" if mismatch == "account" else "claude"
        ),
    }
    if mismatch == "missing-run":
        del payload["claude_pid"]
    result = await run_hook(event, payload)
    if event != "session-end":
        assert json.loads(result) == {"registered": False}
    assert daemon_harness.daemon.status().sessions == before
    assert routing.session_key("claude") in str(await owner.request("status"))


async def test_matching_mailbox_opens_and_ends_without_a_fixture_attachment(
    checkout: Path, daemon_harness: Harness
) -> None:
    run = RunDir.default().path
    run.parent.mkdir(parents=True, exist_ok=True)
    run.symlink_to(daemon_harness.run_dir.path)
    routing = SessionRouting("matching")
    payload: dict[str, object] = {
        "cwd": str(checkout),
        "session_id": routing.session_id,
        "claude_pid": "11",
        "expected_session_key": routing.session_key("kai"),
    }
    assert json.loads(await run_hook("session-start", payload)) == {"registered": True}
    (held,) = daemon_harness.daemon.status().sessions
    assert (held.user, held.run) == ("kai", "11")
    await run_hook("session-end", payload)
    assert not daemon_harness.daemon.status().sessions


async def test_auto_mode_preserves_reviewed_main_input() -> None:
    data: dict[str, object] = {
        "tool_name": "mcp__tty__read_messages",
        "session_id": "s",
        "tool_input": {},
        "claude_pid": "11",
        "permission_mode": "auto",
    }
    assert not await run_hook("pre-tool-stamp", data)
    sub = await run_hook("pre-tool-stamp", {**data, "agent_id": "child"})
    assert '"agent_id": "child"' in sub
    forged = {**data, "tool_input": {"_caller": {"session_id": "other"}}}
    assert "other" not in await run_hook("pre-tool-stamp", forged)
    assert '"deny"' in await run_hook("pre-tool-stamp", {**data, "session_id": ""})


async def test_concurrent_stamps_use_declared_run_only(checkout: Path) -> None:
    cwd, env = Path.cwd(), dict(os.environ)
    data: dict[str, object] = {
        "tool_name": "mcp__tty__who",
        "session_id": "s",
        "tool_input": {},
        "cwd": str(checkout),
    }
    results = await asyncio.gather(
        *(
            run_hook("pre-tool-stamp", {**data, "claude_pid": pid})
            for pid in ("11", "22")
        )
    )
    for pid, text in zip(("11", "22"), results, strict=True):
        caller = {"session_id": "s", "agent_id": pid}
        body = {"hookEventName": "PreToolUse", "updatedInput": {"_caller": caller}}
        assert text == json.dumps({"hookSpecificOutput": body}) + "\n"
    assert '"deny"' in await run_hook("pre-tool-stamp", data)
    assert (Path.cwd(), dict(os.environ)) == (cwd, env)


async def test_checkout_is_selected_by_payload(checkout: Path) -> None:
    data: dict[str, object] = {"cwd": str(checkout)}
    assert "PreCompact" in await run_hook("pre-compact", data)
    assert await run_hook("pre-compact", {"cwd": str(checkout.parent)}) == ""
    assert await run_hook("post-pr", data) == ""
    assert "no usable session id" in await run_hook("session-start", data)
    assert "session resumed" in await run_hook("session-resume", data)
    assert await run_hook("session-end", data) == ""
    with pytest.raises(ValueError, match="Unknown"):
        await run_hook("other", data)


async def test_daemon_does_not_require_cli_on_service_path(
    checkout: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PATH", str(checkout))
    assert "PreCompact" in await run_hook("pre-compact", {"cwd": str(checkout)})


async def test_nudge_stamps_activity_and_deduplicates(checkout: Path) -> None:
    directory = Path.home() / ".punt-labs/biff/unread"
    directory.mkdir(parents=True)
    (directory / "s.json").write_text('{"count": 2, "server_pid": 1}')
    (directory / "s.polling").write_text("True")
    data: dict[str, object] = {
        "cwd": str(checkout),
        "hook_event_name": "PostToolUse",
        "session_id": "s",
    }
    stamp = directory / "s.active"
    result = await run_hook(
        "unread-nudge", {**data, "tool_name": "mcp__tty__read_messages"}
    )
    assert "2 unread biff messages" in result
    assert not stamp.exists()
    assert await run_hook("unread-nudge", data) == ""
    assert stamp.exists()
    assert (directory / "s.nudged").read_text() == "1:2"
    (directory / "s.polling").write_text("False")
    assert await run_hook("unread-nudge", data) == ""
    assert not (directory / "s.nudged").exists()


@pytest.mark.parametrize("display", [True, False])
async def test_prompt_checks_live_mail_without_consuming_it(
    checkout: Path, daemon_harness: Harness, *, display: bool
) -> None:
    run = RunDir.default().path
    run.parent.mkdir(parents=True, exist_ok=True)
    run.symlink_to(daemon_harness.run_dir.path)
    payload: dict[str, object] = {
        "cwd": str(checkout),
        "session_id": "prompt-owner",
        "hook_event_name": "UserPromptSubmit",
        "arrival_source": "live",
        "claude_pid": "11",
    }
    assert "could not open" not in await run_hook("session-start", payload)
    owner = await daemon_harness.connect(
        "prompt-owner", "kai", cwd=str(checkout), main_agent_id="11", client="mcp"
    )
    sender = await daemon_harness.connect("sender", "eric", cwd=str(checkout))
    await sender.request("write", to="kai", message="do not echo me")
    assert not await run_hook("unread-nudge", payload)
    polling = Path.home() / ".punt-labs/biff/unread/prompt-owner.polling"
    polling.write_text("True")
    if not display:
        polling.with_suffix(".json").unlink()
    assert not await run_hook("unread-nudge", {**payload, "claude_pid": "12"})
    warning = await run_hook("unread-nudge", payload)
    assert "unavailable" in warning and "unread" not in warning
    handles = SessionHandleStore(Path.home() / ".punt-labs/biff/sessions")
    routing = SessionRouting("prompt-owner")
    wrong = routing.session_key("other")
    handles.write(routing, wrong)
    warning = await run_hook("unread-nudge", {**payload, "expected_session_key": wrong})
    assert "unavailable" in warning and "unread" not in warning
    handles.write(routing, routing.session_key("kai"))
    assert not polling.with_suffix(".nudged").exists()
    payload["expected_session_key"] = routing.session_key("kai")
    for expected in ("", None, "other:wrong"):
        mismatch = {**payload, "expected_session_key": expected}
        warning = await run_hook("unread-nudge", mismatch)
        assert "mailbox" in warning and "unavailable" in warning
        assert "unread" not in warning and "other:wrong" not in warning
    notice = await run_hook("unread-nudge", payload)
    assert "1 unread biff message" in notice
    assert "do not echo me" not in notice
    assert "call read_messages now" not in notice
    assert not await run_hook("unread-nudge", payload)
    assert "do not echo me" in str(await owner.request("read"))
    await sender.request("write", to="kai", message="second arrival")
    await owner.request("mesg", value="n")
    assert not await run_hook("unread-nudge", payload)
    await owner.request("mesg", value="y")
    assert "1 unread biff message" in await run_hook("unread-nudge", payload)
    assert "second arrival" in str(await owner.request("read"))
    assert not await run_hook("unread-nudge", payload)
    await run_hook("session-end", payload)


@pytest.mark.parametrize("kind", ["wall", "talk", "missing-row"])
async def test_live_prompt_reports_pending_activity_once(
    checkout: Path, daemon_harness: Harness, kind: str
) -> None:
    bus = TalkBus()
    daemon_harness.factory.relay_type = lambda path: TalkBusRelay(path, bus)
    run = RunDir.default().path
    run.parent.mkdir(parents=True, exist_ok=True)
    run.symlink_to(daemon_harness.run_dir.path)
    payload: dict[str, object] = {
        "cwd": str(checkout),
        "session_id": "recipient",
        "expected_session_key": SessionRouting("recipient").session_key("kai"),
        "hook_event_name": "UserPromptSubmit",
        "arrival_source": "live",
        "claude_pid": "11",
    }
    assert "could not open" not in await run_hook("session-start", payload)
    owner = await daemon_harness.connect(
        "recipient", "kai", cwd=str(checkout), main_agent_id="11", client="mcp"
    )
    sender = await daemon_harness.connect("sender", "eric", cwd=str(checkout))
    (Path.home() / ".punt-labs/biff/unread/recipient.polling").write_text("True")
    if kind == "missing-row":
        await owner.request("wall", message="own announcement", duration="1h")
        status = as_str_dict(await owner.request("status"))
        key = as_str_dict(status["data"])["session_key"]
        assert isinstance(key, str)
        await LocalRelay(daemon_harness.factory.built[0]).delete_session(key)
        assert not await run_hook("unread-nudge", payload)
    elif kind == "wall":
        await owner.request("wall", message="my own post", duration="1h")
        assert not await run_hook("unread-nudge", payload)
        await sender.request("wall", message="private post", duration="1h")
        await sender.request("write", to="kai", message="private letter")
        await owner.request("mesg", value="n")
        assert not await run_hook("unread-nudge", payload)
        await owner.request("mesg", value="y")
        notice = await run_hook("unread-nudge", payload)
        assert "wall post" in notice and "1 unread biff message" in notice
        assert "private" not in notice and "eric" not in notice
        assert not await run_hook("unread-nudge", payload)
        await sender.request("wall", message="replacement", duration="1h")
        notice = await run_hook("unread-nudge", payload)
        assert "wall post" in notice and "unread biff" not in notice
        relay = LocalRelay(daemon_harness.factory.built[0])
        current = await relay.get_wall()
        assert current is not None
        for age in (0, 60):
            earlier = current.posted_at - timedelta(seconds=age)
            await relay.set_wall(current.model_copy(update={"posted_at": earlier}))
            assert "wall post" in await run_hook("unread-nudge", payload)
            assert not await run_hook("unread-nudge", payload)
        assert "private letter" in str(await owner.request("read"))
    else:
        await owner.request("tty", name="recipient")
        await sender.request("tty", name="caller")
        invite = await sender.request("talk", to="kai:recipient", message="")
        assert "Invite sent" in str(invite)
        notice = await run_hook("unread-nudge", payload)
        assert "Talk invitation" in notice and "eric" not in notice
        assert not await run_hook("unread-nudge", payload)
        assert "eric" in str(await owner.request("talk_read"))
        assert not await run_hook("unread-nudge", payload)
        await owner.request("talk", to="eric:caller", message="")
        await sender.request("talk_read")
        for line in ("private first", "private second"):
            await sender.request("talk", to="kai:recipient", message=line)
            notice = await run_hook("unread-nudge", payload)
            assert "Talk message" in notice and "private" not in notice
            assert "no authority" not in notice
            assert not await run_hook("unread-nudge", payload)
            assert line in str(await owner.request("talk_read"))
        await owner.request("talk_end")
    await run_hook("session-end", payload)


@pytest.mark.parametrize("damaged", [b"mail:", b"mail:garbage", b"mail:\xff"])
async def test_prompt_repairs_damaged_marker(
    checkout: Path, daemon_harness: Harness, damaged: bytes
) -> None:
    run = RunDir.default().path
    run.parent.mkdir(parents=True, exist_ok=True)
    run.symlink_to(daemon_harness.run_dir.path)
    payload: dict[str, object] = {
        "cwd": str(checkout),
        "session_id": "recover",
        "expected_session_key": SessionRouting("recover").session_key("kai"),
        "hook_event_name": "UserPromptSubmit",
        "arrival_source": "live",
        "claude_pid": "11",
    }
    assert "could not open" not in await run_hook("session-start", payload)
    owner = await daemon_harness.connect(
        "recover", "kai", cwd=str(checkout), main_agent_id="11", client="mcp"
    )
    sender = await daemon_harness.connect("sender", "eric", cwd=str(checkout))
    await sender.request("write", to="kai", message="private mail")
    marker = Path.home() / ".punt-labs/biff/unread/recover.nudged"
    marker.with_suffix(".polling").write_text("True")
    marker.write_bytes(damaged)
    assert "1 unread biff message" in await run_hook("unread-nudge", payload)
    assert marker.read_text().removeprefix("mail:").isdecimal()
    assert not await run_hook("unread-nudge", payload)
    assert "private mail" in str(await owner.request("read"))
    await run_hook("session-end", payload)


@pytest.mark.parametrize("held_run", [None, "22"])
async def test_live_prompt_cannot_recreate_or_replace_a_session(
    checkout: Path, daemon_harness: Harness, held_run: str | None
) -> None:
    run = RunDir.default().path
    run.parent.mkdir(parents=True, exist_ok=True)
    run.symlink_to(daemon_harness.run_dir.path)
    routing = SessionRouting("stale-prompt")
    if held_run:
        await daemon_harness.connect(
            routing.session_id,
            "kai",
            cwd=str(checkout),
            client="mcp",
            main_agent_id=held_run,
        )
    before = daemon_harness.daemon.status().sessions
    handles = SessionHandleStore(run.parent / "sessions")
    key = routing.session_key("kai")
    handles.write(routing, key)
    handles.write_run(routing, "11")
    path = routing.unread_path(daemon_harness.unread_dir)
    path.parent.mkdir(exist_ok=True, parents=True)
    path.with_suffix(".polling").write_text("True")
    result = await run_hook(
        "unread-nudge",
        {
            "cwd": str(checkout),
            "session_id": routing.session_id,
            "hook_event_name": "UserPromptSubmit",
            "expected_session_key": key,
            "arrival_source": "live",
            "claude_pid": "11",
        },
    )
    assert daemon_harness.daemon.status().sessions == before
    assert "unavailable" in result
    assert not path.with_suffix(".nudged").exists()


async def test_live_prompt_connection_failure_is_visible(checkout: Path) -> None:
    handles = SessionHandleStore(Path.home() / ".punt-labs/biff/sessions")
    routing = SessionRouting("offline")
    handles.write(routing, "kai:tty1")
    handles.write_run(routing, "11")
    path = routing.unread_path(Path.home() / ".punt-labs/biff/unread")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    path.with_suffix(".polling").write_text("True")
    payload: dict[str, object] = {
        "cwd": str(checkout),
        "session_id": routing.session_id,
        "hook_event_name": "UserPromptSubmit",
        "expected_session_key": "kai:tty1",
        "arrival_source": "live",
        "claude_pid": "11",
    }
    result = await run_hook("unread-nudge", payload)
    assert "unavailable" in result and "retry" in result
    assert "kai" not in result and str(checkout) not in result
    assert not path.with_suffix(".nudged").exists()


async def test_panel_output_matches_jq() -> None:
    text = "Plan:\nMore text"
    data: dict[str, object] = {
        "tool_name": "mcp__tty__plan",
        "tool_response": [{"text": json.dumps({"result": text})}],
    }
    output = {
        "hookEventName": "PostToolUse",
        "updatedMCPToolOutput": "Plan:",
        "additionalContext": text,
    }
    assert (
        await run_hook("suppress-output", data)
        == json.dumps({"hookSpecificOutput": output}, indent=2) + "\n"
    )


@pytest.mark.parametrize(
    ("script", "tool", "args", "tracker"),
    [
        ("post-bash", "Bash", {"command": "bd update probe-otl --claim"}, "beads"),
        (
            "post-claim",
            "mcp__Linear__save_issue",
            {"id": "PL-1", "state": "In Progress"},
            "Linear",
        ),
    ],
)
def test_claim_context_through_plugin(
    checkout: Path,
    script: str,
    tool: str,
    args: dict[str, str],
    tracker: str,
) -> None:
    payload = {
        "hook_event_name": "PostToolUse",
        "tool_name": tool,
        "tool_input": args,
        "cwd": str(checkout),
    }
    result = subprocess.run(  # noqa: S603
        [_HOOKS / f"{script}.sh"],
        cwd=checkout,
        env={**os.environ, "PATH": proxy_path(Path.home())},
        check=True,
        text=True,
        input=json.dumps(payload),
        capture_output=True,
    )
    assert (
        tracker in json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
    )


@pytest.mark.parametrize(
    ("script", "event"),
    [
        ("post-bash", "post-bash"),
        ("post-claim", "post-claim"),
        ("pr-announce", "post-pr"),
        ("pre-compact", "pre-compact"),
        ("pre-tool-gate", "pre-tool-use"),
        ("pre-tool-stamp", "pre-tool-stamp"),
        ("session-init", "session-start"),
        ("session-resume", "session-resume"),
        ("unread-nudge", "unread-nudge"),
        ("suppress-output", "suppress-output"),
    ],
)
def test_proxy(checkout: Path, script: str, event: str) -> None:
    proxy = checkout / "mcp-proxy"
    proxy.write_text('#!/bin/sh\necho "$@"\ncat\n')
    proxy.chmod(0o755)
    env = {**os.environ, "PATH": f"{checkout}:{os.environ['PATH']}"}

    def invoke() -> str:
        return subprocess.run(  # noqa: S603
            [_HOOKS / f"{script}.sh"],
            cwd=checkout,
            env=env,
            check=True,
            text=True,
            input='{"raw": true}',
            capture_output=True,
        ).stdout

    args = f"--config biff --profile-version 1 --hook {event}"
    assert invoke() == f'{args}\n{{"raw": true}}'
    (Path.home() / ".punt-hooks-kill").touch()
    assert invoke() == ""
