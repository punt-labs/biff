"""Retain privacy-safe diagnostics for foreground hook failures."""

from __future__ import annotations

import logging
import os
from collections.abc import Generator
from contextlib import contextmanager

from biff.claude_code._hook_entry import main as _dispatch

logger = logging.getLogger(__name__)


class ForegroundHook:
    """Invoke hooks and retain privacy-safe foreground failure diagnostics."""

    @staticmethod
    def invoke() -> None:
        """Run the hook entry point; callers own outcome logging."""
        _dispatch()

    @classmethod
    @contextmanager
    def session_cleanup(cls) -> Generator[None]:
        """Log cleanup outcomes without writing exception text or caller data."""
        pid = os.getpid()
        logger.info("Starting session cleanup: pid=%d", pid)
        try:
            yield
        except Exception as exc:
            logger.error(
                "Session cleanup failed: pid=%d error=%s at %s",
                pid,
                type(exc).__name__,
                cls.failure_location(exc),
            )
            raise
        logger.info("Session cleanup finished: pid=%d", pid)

    @classmethod
    def run(cls) -> None:
        """Dispatch a foreground hook, logging unexpected failures before re-raising."""
        try:
            cls.invoke()
        except Exception as exc:
            logger.error(
                "hook_foreground_failed error=%s at %s",
                type(exc).__name__,
                cls.failure_location(exc),
            )
            raise

    @staticmethod
    def failure_location(exc: Exception) -> str:
        """Identify the innermost Biff frame without paths or exception data."""
        location = "unknown"
        frame = exc.__traceback__
        while frame is not None:
            module = frame.tb_frame.f_globals.get("__name__")
            if isinstance(module, str) and module.startswith("biff."):
                location = f"{module}.{frame.tb_frame.f_code.co_name}:{frame.tb_lineno}"
            frame = frame.tb_next
        return location
