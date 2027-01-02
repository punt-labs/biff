"""Read biff's durable log without the line punt-observe writes at startup."""

from __future__ import annotations

from pathlib import Path

STARTUP_MARK = "[INFO] punt_observe.logging.config: Configured "


def records_after_startup(log_file: Path) -> list[str]:
    """Return the log lines biff itself wrote, in order."""
    lines = log_file.read_text(encoding="utf-8").splitlines()
    return [line for line in lines if STARTUP_MARK not in line]
