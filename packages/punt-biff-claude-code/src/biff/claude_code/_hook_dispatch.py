"""Run hook commands and record the detached worker's outcome."""

from __future__ import annotations

from biff.claude_code._hook_foreground import ForegroundHook

__all__ = ["run_hook"]


def run_hook(*, detached: bool) -> None:
    """Run a hook after entry-point logging is configured.

    The outcome is recorded when the worker is detached.
    """
    if detached:
        _run_detached()
    else:
        ForegroundHook.run()


def _run_detached() -> None:
    with ForegroundHook.session_cleanup():
        ForegroundHook.invoke()
