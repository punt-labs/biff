"""The notice printed when no git hooks directory can be resolved."""

from __future__ import annotations

from typing import Final

__all__ = ["HOOKS_DIR_UNRESOLVED_NOTICE"]

HOOKS_DIR_UNRESOLVED_NOTICE: Final = (
    "NOTICE: could not resolve a git hooks directory "
    "(not a git repository, or git is not on PATH); no git hooks were deployed."
)
"""One notice, emitted verbatim by every caller that cannot resolve a hooks
directory (``biff install`` and both ``enable`` surfaces), so the failure never
manifests as a silent "success with zero hooks"."""
