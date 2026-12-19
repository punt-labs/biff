"""Record tool activity and nudge polling sessions once per unread change."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from biff.wire._stdlib import biff_data_dir
from biff.wire.session_routing import SessionRouting
from biff.wire.unread import as_str_dict

__all__ = ["UnreadNudge"]


@dataclass(frozen=True, slots=True)
class UnreadNudge:
    """Access one session's unread file and sibling markers."""

    routing: SessionRouting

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
    def _polling(path: Path) -> bool:
        polling = path.with_suffix(".polling")
        return polling.is_file() and polling.read_text().strip() == "True"

    @classmethod
    def _change(cls, path: Path) -> int:
        state = as_str_dict(json.loads(path.read_text()))
        marker = path.with_suffix(".nudged")
        count = state.get("count", 0)
        if state.get("biff_enabled") is False or not cls._polling(path) or not count:
            marker.unlink(missing_ok=True)
            return 0
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            return 0
        key = f"{state.get('server_pid', '')}:{count}"
        if marker.is_file() and marker.read_text() == key:
            return 0
        marker.write_text(key)
        return count
