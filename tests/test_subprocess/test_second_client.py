"""A second ``biff mcp`` attaching to biffd leaves the first one's session as it was."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

import pytest
from mcp.types import TextContent

if TYPE_CHECKING:
    from fastmcp import Client
    from fastmcp.client.client import CallToolResult

pytestmark = pytest.mark.subprocess

_KAI_ROW = re.compile(r"\bkai:(tty\d+)\s+\S+\s+\S+\s+([+-])\s+([+-])")


def _text(result: CallToolResult) -> str:
    block = result.content[0]
    assert isinstance(block, TextContent)
    return block.text


async def _kai_rows(client: Client[Any]) -> dict[str, tuple[str, str]]:
    """Map each tty ``who`` lists for kai to its presence and plan marks."""
    who = _text(await client.call_tool("who", {}))
    return {tty: (live, plan) for tty, live, plan in _KAI_ROW.findall(who)}


async def test_a_second_client_attaches_without_disturbing_the_first(
    kai_client: Client[Any], second_kai_client: Client[Any]
) -> None:
    await kai_client.call_tool("plan", {"message": "held by the first"})
    mail_before = _text(await kai_client.call_tool("read_messages", {}))
    before = await _kai_rows(kai_client)

    async with second_kai_client:
        await second_kai_client.call_tool("plan", {"message": "held by the second"})
        seen_by_second = await _kai_rows(second_kai_client)
        after = await _kai_rows(kai_client)
        mail_after = _text(await kai_client.call_tool("read_messages", {}))

    # Every session the first had is still listed with the same marks, the second
    # added its own, and the first's next calls were answered as before.
    assert before.items() <= after.items()
    assert len(seen_by_second) > len(before)
    assert mail_after == mail_before
