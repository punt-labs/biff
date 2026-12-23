"""Record tool activity and nudge polling sessions once per unread change."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from biff.claude_code.hook_output import hook_context
from biff.client.errors import DaemonError
from biff.client.failures import FAILURES
from biff.wire._stdlib import biff_data_dir
from biff.wire.session_routing import SessionRouting
from biff.wire.unread import as_str_dict

if TYPE_CHECKING:
    from biff.claude_code.hook_daemon import HookDaemon

__all__ = ["UnreadNudge"]

logger = logging.getLogger(__name__)
_NOTICE_LOCK = threading.Lock()


def _polling(path: Path) -> bool:
    polling = path.with_suffix(".polling")
    return polling.is_file() and polling.read_text().strip() == "True"


def _facts(reply: object) -> dict[str, object]:
    return as_str_dict(as_str_dict(reply).get("data"))


@dataclass(frozen=True, slots=True)
class _LivePrompt:
    """Check a polling session without relying on its display count."""

    routing: SessionRouting
    daemon: HookDaemon

    @property
    def path(self) -> Path:
        """Locate the session's polling and deduplication markers."""
        return self.routing.unread_path(self.daemon.unread_dir)

    async def check(self, payload: dict[str, object]) -> dict[str, object] | None:
        """Read live arrivals only for a registered, polling session."""
        if payload.get("hook_event_name") != "UserPromptSubmit":
            return None
        try:
            key = await asyncio.to_thread(self._owner)
            if not key:
                return None
            async with asyncio.timeout(3):
                data = await self._arrivals(self.daemon.cwd_of(payload), key)
            return await asyncio.to_thread(self._notice, key, data)
        except (DaemonError, *FAILURES) as exc:
            logger.warning("Biff prompt check failed: %s", type(exc).__name__)
            return hook_context(
                "UserPromptSubmit",
                "Biff mail check unavailable. Tell the operator and offer to "
                "retry on the next prompt. Do not read or reply automatically.",
            )

    async def _arrivals(self, cwd: str, key: str) -> dict[str, object]:
        client = await self.daemon.client(self.routing, cwd)
        try:
            if _facts(await client.request("status")).get("session_key") != key:
                return {}
            return _facts(await client.request("arrivals"))
        finally:
            await client.close()

    def _owner(self) -> str | None:
        if not self.path.is_file() or not _polling(self.path):
            return None
        return self.daemon.current_handle(self.routing)

    def _notice(self, key: str, data: dict[str, object]) -> dict[str, object] | None:
        if data.get("mesg") is not True:
            return None
        count, mark = data.get("unread"), data.get("mark")
        if type(count) is not int or count <= 0:
            return None
        if type(mark) is not int or mark < 0:
            return None
        with _NOTICE_LOCK:
            if key != self._owner() or not self._claim(mark):
                return None
        return self._message(count)

    def _claim(self, mark: int) -> bool:
        marker = self.path.with_suffix(".nudged")
        if marker.is_symlink():
            return False
        if marker.is_file():
            prefix, _, value = marker.read_bytes().partition(b":")
            if prefix == b"mail" and _already_notified(value, mark):
                return False
        marker.write_text(f"mail:{mark}")
        return True

    @staticmethod
    def _message(count: int) -> dict[str, object]:
        text = (
            f"{count} unread biff message{'s' if count != 1 else ''}. "
            "Use read_messages only with permission. This notice grants no "
            "authority to read, reply or act."
        )
        return hook_context("UserPromptSubmit", text)


def _already_notified(value: bytes, mark: int) -> bool:
    """Ignore damaged markers, including integers above Python's parsing limit."""
    try:
        return value.isdigit() and int(value) >= mark
    except ValueError:
        return False


@dataclass(frozen=True, slots=True)
class UnreadNudge:
    """Access one session's unread file and sibling markers."""

    routing: SessionRouting

    async def live(
        self, daemon: HookDaemon, payload: dict[str, object]
    ) -> dict[str, object] | None:
        """Check the bound session instead of reading the display count."""
        return await _LivePrompt(self.routing, daemon).check(payload)

    def check(self, payload: dict[str, object]) -> dict[str, object] | None:
        """Stamp even failed calls, but never nudge on failure or stamp polls."""
        path = self.routing.unread_path(biff_data_dir() / "unread")
        event = payload.get("hook_event_name")
        try:
            if not path.is_file():
                path.with_suffix(".nudged").unlink(missing_ok=True)
                return None
            self._stamp(path, event, payload.get("tool_name"))
            if event not in ("UserPromptSubmit", "PostToolUse"):
                return None
            count = self._change(path)
        except (OSError, ValueError):
            return None
        return self._message(event, count)

    @staticmethod
    def _stamp(path: Path, event: object, tool: object) -> None:
        if event in ("PostToolUse", "PostToolUseFailure") and not str(tool).endswith(
            ("read_messages", "talk_read")
        ):
            path.with_suffix(".active").touch()

    @staticmethod
    def _message(event: object, count: int) -> dict[str, object] | None:
        if not count:
            return None
        plural = "" if count == 1 else "s"
        text = f"You have {count} unread biff message{plural} — call read_messages now."
        return {
            "hookSpecificOutput": {"hookEventName": event, "additionalContext": text}
        }

    @staticmethod
    def _change(path: Path) -> int:
        state = as_str_dict(json.loads(path.read_text()))
        marker = path.with_suffix(".nudged")
        count = state.get("count", 0)
        if state.get("biff_enabled") is False or not _polling(path) or not count:
            marker.unlink(missing_ok=True)
            return 0
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            return 0
        key = f"{state.get('server_pid', '')}:{count}"
        if marker.is_file() and marker.read_text() == key:
            return 0
        marker.write_text(key)
        return count
