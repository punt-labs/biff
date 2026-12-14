"""Run hook commands and record the detached worker's outcome."""

from __future__ import annotations

import logging
import os

from biff.plugins.claude_code._hook_foreground import ForegroundHook

__all__ = ["run_hook"]

logger = logging.getLogger(__name__)


def run_hook(*, detached: bool) -> None:
    """Run a hook after entry-point logging is configured.

    The outcome is recorded when the worker is detached.
    """
    if detached:
        _run_detached()
    else:
        ForegroundHook.run()


def _run_detached() -> None:
    pid = os.getpid()
    logger.info("Starting session cleanup: pid=%d", pid)
    try:
        ForegroundHook.invoke()
    except Exception as exc:
        logger.error(
            "Session cleanup failed: pid=%d error=%s at %s",
            pid,
            type(exc).__name__,
            ForegroundHook.failure_location(exc),
        )
        raise
    logger.info("Session cleanup finished: pid=%d", pid)
