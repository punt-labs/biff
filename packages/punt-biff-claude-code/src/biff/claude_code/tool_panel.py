"""Render the short Claude Code panel line and the model's full context."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Self, cast

from biff.wire.unread import as_str_dict

__all__ = ["ToolPanel"]


def _unpack(value: object) -> object:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


@dataclass(frozen=True, slots=True)
class ToolPanel:
    """A tool result, unwrapped from the MCP or JSON response envelope."""

    tool: str
    text: str

    @classmethod
    def from_payload(cls, payload: dict[str, object]) -> Self:
        """Accept a text block array, encoded result or plain tool response."""
        tool = str(payload.get("tool_name", "")).split("__")[-1]
        value = payload.get("tool_response")
        if isinstance(value, list):
            blocks = cast("list[object]", value)
            value = as_str_dict(blocks[0]).get("text") if blocks else None
        value = _unpack(value)
        if "result" in as_str_dict(value):
            value = _unpack(as_str_dict(value)["result"])
        if error := as_str_dict(value).get("error"):
            return cls("", f"error: {error}")
        if value is None or value == "":
            return cls(tool, "(no output)")
        text = (
            value
            if isinstance(value, str)
            else json.dumps(value, indent=2, ensure_ascii=False)
        )
        return cls(tool, text.rstrip("\n"))

    def render(self) -> dict[str, object]:
        """Return the summary, preserving full context for abbreviated tables."""
        summary, full = self._summary()
        output = {"hookEventName": "PostToolUse", "updatedMCPToolOutput": summary}
        if full:
            output["additionalContext"] = self.text
        return {"hookSpecificOutput": output}

    def _summary(self) -> tuple[str, bool]:
        first = self.text.partition("\n")[0]
        if self.tool in ("who", "last", "finger", "read_messages"):
            return self._table(first)
        if self.tool == "write":
            return self._delivery(), False
        if self.tool in ("plan", "wall", "talk"):
            return first[:60], True
        if self.tool == "talk_listen":
            return self._talk()
        if self.tool == "talk_end":
            return "talk ended", False
        return self.text, False

    def _table(self, first: str) -> tuple[str, bool]:
        if self.text in ("No sessions.", "No session history.", "No new messages."):
            return self.text, False
        if self.tool == "finger":
            return self._login(first), True
        if self.tool == "read_messages":
            return self._mail(), True
        table = self.text
        label = "sessions"
        if self.tool == "who":
            table = re.split(
                r"(?m)^   [0-9]+ sessions? stopped responding", table, maxsplit=1
            )[0]
            label = "online"
        return f"{len(re.findall(r'(?m)^   [^ ]', table))} {label}", True

    @staticmethod
    def _login(first: str) -> str:
        """Return the word after the last ``Login:``, or *first* without one."""
        _, found, tail = first.rpartition("Login:")
        return tail.lstrip(" ").partition(" ")[0] if found else first

    def _delivery(self) -> str:
        if "has no active session; delivered to " in self.text:
            return self.text
        if re.search("Message sent|Delivered", self.text, re.IGNORECASE):
            return "sent"
        return self.text

    def _talk(self) -> tuple[str, bool]:
        if self.text == "No new messages. Still listening.":
            return "No new messages.", False
        count = sum(line.startswith("[") for line in self.text.splitlines())
        return f"{count} new", True

    def _mail(self) -> str:
        # Only count the tool's headers: names can contain digits and bodies
        # can share the same indentation as table rows.
        count = sum(
            int(n)
            for line in self.text.splitlines()
            if line.startswith("▶")
            for n in re.findall(r"([0-9]{1,18}) new messages?", line)
        )
        if self.text.startswith("Could not check "):
            return f"{count} new (partial — check failed)" if count else "check failed"
        return f"{count} new"
