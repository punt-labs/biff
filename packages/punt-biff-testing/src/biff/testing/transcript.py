"""Transcript capture and rendering for biff integration tests.

Records MCP tool calls and responses during test runs, then renders
them as human-readable demo output showing biff in action.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from mcp.types import TextContent

from biff.client.caller_identity import CALLER_KEY
from biff.testing.caller import DEFAULT_CALLER

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from fastmcp import Client


# Each tool's slash-command form; ``None`` when a call lacks the arguments the
# form shows, which falls back to the generic rendering.
_SLASH: dict[str, Callable[[Mapping[str, object]], str | None]] = {
    "plan": lambda a: f'/plan "{a["message"]}"' if "message" in a else None,
    "finger": lambda a: f"/finger {a['user']}" if "user" in a else None,
    "mesg": lambda a: (
        f"/mesg {'on' if a['enabled'] else 'off'}" if "enabled" in a else None
    ),
    "write": lambda a: (
        f'/write {a["to"]} "{a["message"]}"' if "to" in a and "message" in a else None
    ),
    "read_messages": lambda _: "/read",
    "who": lambda _: "/who",
}


@dataclass(frozen=True)
class TranscriptEntry:
    """A single tool call and its response."""

    tool: str
    arguments: dict[str, object]
    result: str
    is_error: bool = False
    user: str = ""

    def command(self) -> str:
        """Format this entry as a terminal-style command."""
        prefix = f"{self.user} " if self.user else ""
        render = _SLASH.get(self.tool)
        slash = render(self.arguments) if render else None
        if slash is None:
            arg_str = " ".join(f"{k}={v!r}" for k, v in self.arguments.items())
            slash = f"/{self.tool} {arg_str}".rstrip()
        return f"{prefix}> {slash}"


@dataclass
class Transcript:
    """Captured sequence of tool calls and responses."""

    title: str
    description: str = ""
    entries: list[TranscriptEntry] = field(default_factory=list[TranscriptEntry])

    def add(
        self,
        tool: str,
        arguments: dict[str, object],
        result: str,
        *,
        is_error: bool = False,
        user: str = "",
    ) -> None:
        """Record a tool call and its response."""
        self.entries.append(
            TranscriptEntry(
                tool=tool,
                arguments=arguments,
                result=result,
                is_error=is_error,
                user=user,
            )
        )

    def render(self) -> str:
        """Render the transcript as human-readable demo output."""
        lines: list[str] = [f"# {self.title}"]
        if self.description:
            lines.append(f"# {self.description}")
        lines.append("")

        for entry in self.entries:
            lines.append(entry.command())
            if entry.is_error:
                lines.append(f"ERROR: {entry.result}")
            else:
                lines.append(entry.result)
            lines.append("")

        return "\n".join(lines)


@dataclass
class RecordingClient:
    """Wraps a FastMCP Client to record tool calls into a Transcript."""

    client: Client[Any]
    transcript: Transcript
    user: str = ""

    async def call(self, tool_name: str, **kwargs: object) -> str:
        """Call a tool and record the interaction in the transcript.

        The call declares :data:`~biff.testing.caller.DEFAULT_CALLER` the way
        the stamping hook does.  Pass ``_caller=...`` to act as another
        caller, or ``_caller=None`` to send none (the unidentified path).
        """
        if CALLER_KEY not in kwargs:
            kwargs = {**kwargs, CALLER_KEY: DEFAULT_CALLER}
        sent = {k: v for k, v in kwargs.items() if not (k == CALLER_KEY and v is None)}
        result = await self.client.call_tool(tool_name, sent)
        is_error = bool(result.is_error)
        text_parts = [
            block.text for block in result.content if isinstance(block, TextContent)
        ]
        text = "\n".join(text_parts) if text_parts else "(no output)"
        self.transcript.add(
            tool_name,
            {k: v for k, v in kwargs.items() if k != CALLER_KEY},
            text,
            is_error=is_error,
            user=self.user,
        )
        return text
