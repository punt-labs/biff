"""Other live sessions in the same repo, read from the active-session files."""

from __future__ import annotations

import logging
import pathlib

from biff.plugins.claude_code.hints import repo_common_root

logger = logging.getLogger(__name__)

__all__ = ["detect_collisions"]


def detect_collisions(data: dict[str, object] | None = None) -> list[str]:
    """Find other active sessions in the same repo (main checkout or any worktree).

    Reads ``~/.punt-labs/biff/active/`` files and returns session keys whose
    repo_name matches AND whose worktree_root matches (or is absent,
    which conservatively counts as a collision).  ``worktree_root``
    comparison is a plain string match — the current side is the
    repo-common-root, so two sessions in *different* linked worktrees of
    the same repo are treated as one coordination unit, matching
    the hint directory's scope. A stored row containing the nearest worktree
    toplevel instead of the common root cannot match a linked worktree's
    common-root coordinate.

    The repo name and the worktree root both come from the payload's ``cwd``
    when *data* carries one, else from the process's own cwd.

    Returns an empty list when there is no git root or no active dir.
    """
    from biff._stdlib import (  # noqa: PLC0415
        active_dir,
        find_git_root,
        get_repo_slug,
        sanitize_repo_name,
    )

    repo_root = find_git_root(_payload_cwd(data))
    if repo_root is None:
        return []
    current_repo = sanitize_repo_name(get_repo_slug(repo_root) or repo_root.name)
    current_worktree = repo_common_root(data)

    adir = active_dir()
    if not adir.is_dir():
        return []

    return [
        row[0]
        for row in _rows(adir)
        if _is_collision(row, current_repo, current_worktree)
    ]


def _payload_cwd(data: dict[str, object] | None) -> pathlib.Path | None:
    """Return the hook payload's ``cwd`` as a path, or None to use the process's."""
    cwd = data.get("cwd") if data else None
    return pathlib.Path(cwd) if isinstance(cwd, str) and cwd else None


def _rows(adir: pathlib.Path) -> list[list[str]]:
    """Return every readable active-session file's lines; none if unlistable."""
    try:
        return [r for f in adir.iterdir() if f.is_file() and (r := _active_lines(f))]
    except OSError as exc:
        logger.warning("active sessions in %s unlistable: %s", adir, type(exc).__name__)
        return []


def _active_lines(active_file: pathlib.Path) -> list[str]:
    """Return an active-session file's lines, or none if unreadable or short."""
    try:
        lines = active_file.read_text().strip().splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        logger.warning(
            "active session file %s is unreadable: %s", active_file, type(exc).__name__
        )
        return []
    return lines if len(lines) >= 2 else []


def _is_collision(row: list[str], repo: str, worktree: str) -> bool:
    """Whether a row names this repo and worktree; a missing worktree matches."""
    file_worktree = row[2] if len(row) >= 3 else ""
    return row[1] == repo and not (
        file_worktree and worktree and file_worktree != worktree
    )
