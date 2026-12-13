"""Where biff's repository enablement markers live, per deployment scope."""

from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING, final

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["Scope", "enabled_marker_path", "scope_dir"]


@final
class Scope(StrEnum):
    """The deployment scope of an explicit repository toggle."""

    PROJECT = "project"
    LOCAL = "local"


def scope_dir(repo_root: Path, scope: Scope) -> Path:
    """Return the shared or checkout-private biff directory."""
    base = repo_root / ".punt-labs"
    return base / "biff" if scope == Scope.PROJECT else base / "local" / "biff"


def enabled_marker_path(repo_root: Path) -> Path:
    """Path to the committed enablement marker ``.punt-labs/biff/enabled``.

    Enablement is repo policy: the marker is a git-tracked file that travels
    with the repo, not a per-user setting.  Its presence is the single source
    of truth for "biff is on for this repo."
    """
    return scope_dir(repo_root, Scope.PROJECT) / "enabled"
