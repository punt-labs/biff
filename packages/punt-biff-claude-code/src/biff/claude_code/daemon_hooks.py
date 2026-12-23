"""Run Claude Code hook operations without borrowing biffd's stdin, cwd or run."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from biff.claude_code import hook
from biff.claude_code._hook_foreground import ForegroundHook
from biff.claude_code.claim_reminder import PostToolHooks
from biff.claude_code.daemon_session import DaemonSessionOpener
from biff.claude_code.daemon_session_end import DaemonSessionCloser
from biff.claude_code.hook_daemon import HookDaemon
from biff.claude_code.hook_enablement import biff_enablement
from biff.claude_code.hook_output import hook_context, post_tool_use_context
from biff.claude_code.marker_note import UnreadableMarkerNote
from biff.claude_code.session_output import with_channel_warning
from biff.claude_code.tool_panel import ToolPanel
from biff.claude_code.unread_nudge import UnreadNudge
from biff.client.caller_stamp import BIFF_TOOL_RE, CallerStamper, stamp_failure
from biff.wire.fault import Fault

__all__ = ["run_hook"]

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class HookRequest:
    """Keep the harness's identity and repository scoped to one request."""

    event: str
    payload: dict[str, object]

    def _daemon(self) -> HookDaemon:
        user = self.payload.get("user", "")
        proof = self.payload.get("account_proof")
        end = (
            self.payload.get("rollback_proof")
            if self.event == "session-start"
            else proof
        )
        if (
            not isinstance(user, str)
            or not isinstance(proof, str | None)
            or not isinstance(end, str | None)
        ):
            raise ValueError("invalid account proof")
        return HookDaemon.for_host(
            start=False, run=self.run, account=(user, proof, end)
        )

    @property
    def run(self) -> str:
        """Return only the harness PID supplied by the authenticated proxy."""
        pid = self.payload.get("claude_pid")
        return pid if isinstance(pid, str) and pid.isdecimal() else ""

    def stamp(self) -> dict[str, object] | None:
        """Deny on stamping failure; never stamp with the daemon's own PID."""
        with Fault.recording_exception() as fault:
            result = CallerStamper(self.run or None).stamp(self.payload)
            # Claude auto mode rejects input edits after its permission review.
            # The authenticated MCP connection already identifies the main caller.
            if result and self._reviewed_main_input(result):
                return None
            return result
        if fault.exc is not None:
            tool = self.payload.get("tool_name")
            if isinstance(tool, str) and BIFF_TOOL_RE.fullmatch(tool):
                return stamp_failure(tool, fault.exc)
        return None

    def _reviewed_main_input(self, result: dict[str, object]) -> bool:
        args = self.payload.get("tool_input")
        output = result.get("hookSpecificOutput")
        return (
            self.payload.get("permission_mode") == "auto"
            and not self.payload.get("agent_id")
            and isinstance(args, dict)
            and "_caller" not in args
            and isinstance(output, dict)
            and "updatedInput" in output
        )

    async def dispatch(self) -> dict[str, object] | None:
        """Route only known events, keeping blocking file and git work off the loop."""
        if self.event == "pre-tool-stamp":
            return self.stamp()
        if self.event == "suppress-output":
            return ToolPanel.from_payload(self.payload).render()
        if self.event not in {
            "session-start",
            "session-resume",
            "session-end",
            "pre-tool-use",
            "post-bash",
            "post-claim",
            "post-pr",
            "pre-compact",
            "unread-nudge",
        }:
            msg = f"Unknown claude-code event: {self.event}"
            raise ValueError(msg)
        raw = self.payload.get("cwd")
        if not isinstance(raw, str) or not Path(raw).is_absolute():
            return None
        cwd = Path(raw)
        if self.event == "pre-tool-use":
            return await asyncio.to_thread(hook.run_pre_tool_use, self.payload, cwd)
        return await self.checkout(cwd)

    async def checkout(self, cwd: Path) -> dict[str, object] | None:
        """Check the named checkout before consulting its session state."""
        try:
            enabled = await asyncio.to_thread(biff_enablement, cwd)
        except OSError as exc:
            if self.event in {"session-start", "session-resume"}:
                note = UnreadableMarkerNote(exc).report()
                return hook_context("SessionStart", note) if note else None
            enabled = False
        if self.event == "session-end":
            with ForegroundHook.session_cleanup():
                await self.end(enabled=enabled)
            return None
        if not enabled:
            return None
        if self.event == "unread-nudge":
            return await self._nudge()
        if self.event in {"session-start", "session-resume"}:
            return await self.start()
        return await asyncio.to_thread(self.context)

    async def _nudge(self) -> dict[str, object] | None:
        routing = HookDaemon.routing_of(self.payload)
        if routing is None:
            return None
        nudge = UnreadNudge(routing)
        if self.payload.get("arrival_source") == "live":
            daemon = self._daemon()
            return await nudge.live(daemon, self.payload)
        return await asyncio.to_thread(nudge.check, self.payload)

    def context(self) -> dict[str, object] | None:
        """Compute compact and post-tool responses with the CLI's handlers."""
        if self.event == "pre-compact":
            return hook_context("PreCompact", hook.handle_pre_compact(self.payload))
        handlers = PostToolHooks.default()
        handler = {
            "post-bash": handlers.bash,
            "post-claim": handlers.claim,
            "post-pr": hook.handle_post_pr,
        }[self.event]
        text = handler(self.payload)
        return post_tool_use_context(text) if text is not None else None

    async def start(self) -> dict[str, object]:
        """Open the declared session before constructing startup context."""
        note = ""
        key = None
        with Fault.recording_exception() as fault:
            daemon = self._daemon()
            key = await DaemonSessionOpener(daemon).open(self.payload)
            if key is None:
                note = (
                    "biff could not open this session: the SessionStart payload names "
                    "no usable session id."
                )
        if fault.exc is not None:
            logger.warning("SessionStart registration failed: %s", fault.kind)
            note = hook.open_failure(fault.exc)
        if "expected_session_key" in self.payload:
            return self._registration(key)
        return await asyncio.to_thread(self.start_context, note)

    def _registration(self, key: str | None) -> dict[str, object]:
        """Report this opening only, without the host's startup instructions."""
        return {"registered": bool(key) and key == self.payload["expected_session_key"]}

    def start_context(self, note: str) -> dict[str, object]:
        """Use only harness settings supplied with this invocation."""
        text = (
            hook.handle_session_resume()
            if self.event == "session-resume"
            else hook.handle_session_start(self.payload)
        )
        output = hook_context("SessionStart", f"{text} {note}" if note else text)
        raw = self.payload.get("hook_env")
        env = (
            {
                key: value
                for key, value in cast("dict[str, object]", raw).items()
                if isinstance(value, str)
            }
            if isinstance(raw, dict)
            else {}
        )
        env["CLAUDE_PID"] = self.run
        return with_channel_warning(output, self.payload, env)

    async def end(self, *, enabled: bool) -> None:
        """Keep replaced runs intact and end known sessions even after disable."""
        daemon = self._daemon()
        routing = daemon.routing_of(self.payload)
        if routing is None or (not enabled and not daemon.handles.read(routing)):
            return
        outcome = await DaemonSessionCloser(daemon).end(self.payload, tidy=enabled)
        if enabled and outcome == "ended":
            await asyncio.to_thread(hook.clear_session_plan, self.payload)


async def run_hook(event: str, payload: dict[str, object]) -> str:
    """Return the hook's exact stdout, including the newline on JSON replies."""
    output = await HookRequest(event, payload).dispatch()
    if output is None:
        return ""
    if event in {"suppress-output", "unread-nudge"}:
        return json.dumps(output, indent=2, ensure_ascii=False) + "\n"
    return json.dumps(output) + "\n"
