"""Record tool activity and nudge polling sessions once per unread change."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, cast

from biff.claude_code.hook_output import hook_context
from biff.client.errors import DaemonError
from biff.client.failures import FAILURES
from biff.wire._stdlib import biff_data_dir
from biff.wire.models import WallPost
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
            # An expectation may veto a check, never select the mailbox.
            if payload.get("expected_session_key") != key:
                return hook_context(
                    "UserPromptSubmit",
                    "Biff mail check unavailable: the mailbox does not match this "
                    "session. Tell the user; `biff doctor` shows the repair.",
                )
            async with asyncio.timeout(3):
                data = await self._arrivals(self.daemon.cwd_of(payload), key)
            return await asyncio.to_thread(self._notice, key, data)
        except (DaemonError, *FAILURES) as exc:
            logger.warning("Biff prompt check failed: %s", type(exc).__name__)
            return hook_context(
                "UserPromptSubmit",
                "Biff mail check unavailable; retry on the next prompt. "
                "Tell the user if it keeps failing; `biff doctor` shows why.",
            )

    async def _arrivals(self, cwd: str, key: str) -> dict[str, object]:
        client = await self.daemon.client(
            self.routing, cwd, expected_session_key=key, current_run_only=True
        )
        try:
            if _facts(await client.request("status")).get("session_key") != key:
                msg = "attached mailbox differs from the polling handle"
                raise ValueError(msg)
            return _facts(await client.request("arrivals"))
        finally:
            await client.close()

    def _owner(self) -> str | None:
        if not _polling(self.path):
            return None
        return self.daemon.current_handle(self.routing)

    def _notice(self, key: str, data: dict[str, object]) -> dict[str, object] | None:
        if data.get("mesg") is not True:
            return None
        with _NOTICE_LOCK:
            if key != self._owner():
                return None
            return _Pending(data).claim(self.path.with_suffix(".nudged"))


@dataclass(frozen=True, slots=True)
class _Pending:
    """Reduce an authenticated snapshot to content-free prompt indications."""

    data: dict[str, object]

    def _own_post(self, post: WallPost) -> bool:
        tty = self.data.get("tty_name")
        return post.from_user == self.data.get("user") and (
            not tty or post.from_tty == tty
        )

    def _wall(self) -> int | None:
        if not self.data.get("wall"):
            return None
        post = WallPost.model_validate(self.data["wall"])
        if post.is_expired or self._own_post(post):
            return None
        mark = self.data.get("wall_mark")
        return mark if type(mark) is int and mark > 0 else None

    def _mail(self) -> tuple[int, str] | None:
        count, mark = self.data.get("unread"), self.data.get("mark")
        if type(count) is int and count > 0 and type(mark) is int and mark >= 0:
            return mark, f"{count} unread biff message{'s' if count != 1 else ''}"
        return None

    def _items(self) -> dict[str, tuple[int, str]]:
        items: dict[str, tuple[int, str]] = {}
        if mail := self._mail():
            items["mail"] = mail
        if wall := self._wall():
            items["wall"] = wall, "New wall post"
        talk = as_str_dict(self.data.get("talk_marks"))
        for kind, label in (("invite", "Talk invitation"), ("message", "Talk message")):
            stamp = talk.get(kind)
            if type(stamp) is int and stamp > 0:
                items[kind] = stamp, label
        return items

    @staticmethod
    def _previous(marker: Path) -> dict[str, int]:
        seen: dict[str, int] = {}
        if not marker.is_file():
            return seen
        for line in marker.read_bytes().splitlines():
            name, _, value = line.partition(b":")
            if name not in (b"mail", b"wall", b"invite", b"message"):
                continue
            if value.isdigit() and len(value) <= 20:
                seen[name.decode("ascii")] = int(value)
        return seen

    def claim(self, marker: Path) -> dict[str, object] | None:
        """Record only indications from this snapshot, preserving other marks."""
        if marker.is_symlink():
            return None
        seen = self._previous(marker)
        labels: list[str] = []
        for kind, (mark, label) in self._items().items():
            if mark > seen.get(kind, -1):
                seen[kind] = mark
                labels.append(label)
        if not labels:
            return None
        marker.write_text("\n".join(f"{k}:{v}" for k, v in seen.items()))
        return hook_context("UserPromptSubmit", ". ".join(labels) + ".")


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
    def _silent(state: dict[str, object], path: Path) -> bool:
        off = state.get("biff_enabled") is False or not _polling(path)
        return off or not state.get("count")

    @staticmethod
    def _valid_count(count: object) -> bool:
        return isinstance(count, int) and not isinstance(count, bool) and count >= 0

    @staticmethod
    def _change(path: Path) -> int:
        state = as_str_dict(json.loads(path.read_text()))
        marker = path.with_suffix(".nudged")
        count = state.get("count", 0)
        if UnreadNudge._silent(state, path):
            marker.unlink(missing_ok=True)
            return 0
        if not UnreadNudge._valid_count(count):
            return 0
        key = f"{state.get('server_pid', '')}:{count}"
        if marker.is_file() and marker.read_text() == key:
            return 0
        marker.write_text(key)
        return cast("int", count)
