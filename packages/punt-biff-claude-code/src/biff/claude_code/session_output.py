"""Add the channel warning to SessionStart output without ever losing the output."""

from __future__ import annotations

import importlib
import logging
import os
from collections.abc import Mapping
from typing import Protocol, cast

from biff.claude_code.poll_command import PollCommand

__all__ = ["with_channel_warning"]

logger = logging.getLogger(__name__)

_WARNING_MODULE = "biff.claude_code.startup_warning"


class _Warner(Protocol):
    @classmethod
    def add_to(
        cls,
        output: dict[str, object],
        data: dict[str, object],
        env: Mapping[str, str] | None = None,
    ) -> dict[str, object]:
        """Return *output* with the warning added."""
        ...


def _warn(
    warner: type[_Warner],
    output: dict[str, object],
    data: dict[str, object],
    env: Mapping[str, str],
) -> dict[str, object]:
    if env is os.environ:
        return warner.add_to(output, data)
    return warner.add_to(output, data, env)


def with_channel_warning(
    output: dict[str, object],
    data: dict[str, object],
    env: Mapping[str, str] = os.environ,
) -> dict[str, object]:
    """Return SessionStart *output* with the channel warning for the payload *data*.

    A failing warning must never cost the output.  The warning module is
    imported here, inside the guard, so a fault in any part of the warning, or
    in the import itself, is logged at WARNING and biff's own session context is
    still emitted.  The log is not shown to anyone, so the model is also told
    the check failed.
    """
    try:
        module = importlib.import_module(_WARNING_MODULE)
        warner = cast("type[_Warner]", module.StartupWarning)
        return _warn(warner, output, data, env)
    except Exception:
        logger.warning("channel warning failed at SessionStart", exc_info=True)
        specific = cast("dict[str, object]", output["hookSpecificOutput"])
        command = PollCommand.for_env(env).text
        context = (
            f"{specific['additionalContext']} biff could not check whether "
            f"channels are live; if messages do not arrive, run {command}."
        )
        return {
            **output,
            "hookSpecificOutput": {**specific, "additionalContext": context},
        }
