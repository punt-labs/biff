"""A stand-in ``gh`` executable for tests."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


def fake_gh(tmp_path: Path, exit_code: int) -> str:
    """Write an executable that stands in for ``gh`` and exits *exit_code*."""
    gh = tmp_path / "gh"
    gh.write_text(f"#!/bin/sh\nexit {exit_code}\n")
    gh.chmod(0o755)
    return str(gh)
