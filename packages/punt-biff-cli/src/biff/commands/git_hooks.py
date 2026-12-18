"""Git hook deployment for biff (DES-017).

Deploys thin dispatcher lines into ``.git/hooks/`` files.
Coexists with existing hooks (e.g. beads post-merge) by
appending/removing a marked block rather than overwriting.
"""

from __future__ import annotations

import logging
import os
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

from biff.wire._stdlib import ensure_real_dir, is_regular_file
from biff.wire.git_repo import git_query
from biff.wire.git_root import find_git_root

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

# Marker comments bracket the biff dispatch line so we can
# identify and remove our additions without touching other hooks.
_MARKER_START = "# >>> biff hook dispatcher (DES-017)"
_MARKER_END = "# <<< biff hook dispatcher"
# What is left of a hook once the biff block is gone, when nothing else was in it.
_EMPTY_HOOK_BODIES = frozenset({"", "#!/usr/bin/env bash", "#!/bin/sh"})


def resolve_hooks_dir(repo_root: Path) -> Path | None:
    """Resolve the git hooks directory for *repo_root*.

    ``<root>/.git/hooks`` is wrong for two common layouts: in a linked
    worktree ``.git`` is a *file* (so that dir does not exist and hooks
    live under the main repository's common git dir), and ``core.hooksPath``
    can relocate hooks anywhere.  ``git rev-parse --git-path hooks`` is the
    one lookup that honors worktree/submodule redirection AND
    ``core.hooksPath`` -- asking git avoids reimplementing its rules.

    Git prints an absolute path for worktrees and an absolute
    ``core.hooksPath``; otherwise it prints a path relative to *repo_root*
    (``.git/hooks`` or a relative ``core.hooksPath``), which we anchor to
    *repo_root*.  Returns ``None`` when *repo_root* is not a git repository
    or ``git`` is not on ``PATH``.
    """
    try:
        result = git_query(repo_root, "rev-parse", "--git-path", "hooks")
    except FileNotFoundError:
        return None
    if result.returncode != 0:
        return None

    hooks = Path(os.fsdecode(result.stdout).strip())
    return hooks if hooks.is_absolute() else repo_root / hooks


# Map of hook name → dispatch command.
# Each entry becomes a block appended to .git/hooks/<name>.
# ``2>/dev/null || true`` is a deliberate total suppression: a git hook must
# never break the developer's git command. If ``biff hook`` is missing, errors,
# or the repo is not biff-enabled, the dispatcher stays silent and exits 0 so
# the commit/push proceeds unimpeded (biff gates on the marker inside).
GIT_HOOKS: dict[str, str] = {
    "post-commit": "biff hook git post-commit 2>/dev/null || true",
    "pre-push": 'biff hook git pre-push "$1" 2>/dev/null || true',
}

# Hooks earlier releases deployed and biff no longer handles.  Enable and remove
# strip biff's block from them, so no hook is left calling a command that is gone.
_RETIRED_GIT_HOOKS: tuple[str, ...] = ("post-checkout",)


class _UneditableHookError(Exception):
    """A hook biff will not rewrite; the message says why it is left as it is."""


def _biff_block(command: str) -> str:
    """Build the marked block for a biff dispatch line."""
    return f"{_MARKER_START}\n{command}\n{_MARKER_END}\n"


def _has_biff_block(content: str) -> bool:
    """Check if a hook file already contains a biff block."""
    return _MARKER_START in content


def _remove_biff_block(content: str) -> str:
    """Remove the biff block from hook file content.

    Raises:
        _UneditableHookError: the block has a start marker but no end marker, so the
            lines after it may be the user's and none can be removed safely.
    """
    lines = content.splitlines(keepends=True)
    result: list[str] = []
    in_block = False
    for line in lines:
        if _MARKER_START in line:
            in_block = True
            continue
        if in_block and _MARKER_END in line:
            in_block = False
            continue
        if not in_block:
            result.append(line)
    if in_block:
        raise _UneditableHookError("biff block has no end marker")
    return "".join(result)


def _read_hook(hook_path: Path) -> str:
    """Return a hook's text, or raise :class:`_UneditableHookError` saying why not."""
    try:
        return hook_path.read_text()
    except UnicodeDecodeError as exc:
        raise _UneditableHookError("not UTF-8 text") from exc
    except OSError as exc:
        raise _UneditableHookError(f"unreadable: {exc.strerror}") from exc


def _holds_biff_block(hook_path: Path) -> bool:
    """Return whether *hook_path* is a regular, readable file with a biff block.

    A current hook biff cannot read is reported as not holding one, so doctor
    lists it as out of date, which is the only place the user would learn of it.
    """
    if not is_regular_file(hook_path):
        return False
    try:
        return _has_biff_block(_read_hook(hook_path))
    except _UneditableHookError:
        return False


def _outcome(name: str, label: str, change: Callable[[], bool]) -> list[str]:
    """Run one hook *change*; report *label* if it changed, or why it was left.

    A hook biff will not touch is logged and reported, never fatal, so one odd
    hook cannot stop the others from being written.
    """
    try:
        return [label] if change() else []
    except _UneditableHookError as exc:
        reason = str(exc)
    except OSError as exc:
        reason = exc.strerror or type(exc).__name__
    logger.warning("left git hook %s as it is: %s", name, reason)
    return [f"{name} (left: {reason})"]


def _refuse_symlink_holding_block(hook_path: Path) -> None:
    """Raise when the symlink *hook_path* leads to a hook holding biff's block.

    Git follows the link and runs the dispatcher, but biff never rewrites
    through a link: its target may be shared by other repositories.  Reading
    it to check for the marker changes nothing.
    """
    try:
        held = _has_biff_block(_read_hook(hook_path))
    except _UneditableHookError:
        return  # nothing readable to strip; doctor reports the retired case
    if held:
        raise _UneditableHookError("a symlink; remove biff's lines from its target")


def deploy_git_hooks(repo_root: Path | None = None) -> list[str]:
    """Deploy biff dispatch lines into ``.git/hooks/``.

    For each hook in :data:`GIT_HOOKS`:
    - If the hook file doesn't exist, creates it with a shebang + biff block.
    - If the file exists but has no biff block, appends the block.
    - If the file already has a biff block, replaces it (idempotent).

    Each hook in :data:`_RETIRED_GIT_HOOKS` loses its biff block; other content
    in it is kept, and a file left empty is deleted.

    Returns the names of the hooks created or updated, then each retired hook
    cleaned up as ``"<name> (removed)"``, so a report never shows it as installed.
    A hook biff will not rewrite (unreadable, or a biff block with no end
    marker) is left untouched and reported as ``"<name> (left: <reason>)"``.
    """
    root = repo_root or find_git_root()
    if root is None:
        return []

    hooks_dir = _prepare_hooks_dir(root)
    if hooks_dir is None:
        return []

    deployed = [
        entry
        for name, command in GIT_HOOKS.items()
        for entry in _outcome(
            name,
            name,
            partial(_deploy_one_hook, hooks_dir / name, _biff_block(command)),
        )
    ]
    cleaned = [
        entry
        for name in _RETIRED_GIT_HOOKS
        for entry in _outcome(
            name, f"{name} (removed)", partial(_strip_biff_block, hooks_dir / name)
        )
    ]
    return deployed + cleaned


def _prepare_hooks_dir(root: Path) -> Path | None:
    """Resolve *root*'s hooks directory and make sure it exists as a real dir."""
    hooks_dir = resolve_hooks_dir(root)
    if hooks_dir is None:
        # Never a silent skip: surface that git could not resolve a hooks
        # directory (not a git repo, or git missing) so the install path can
        # tell the user rather than deploying nothing without a word.
        logger.warning("no git hooks directory resolved for %s; deployed nothing", root)
        return None
    # Parent-dir symlink guard (parity with ci_workflow / write_enabled_marker).
    # Only components *inside* the repo can be committed and thus attacker-set,
    # so we police those with ensure_real_dir. A hooks dir OUTSIDE the repo
    # (a linked worktree's common git dir, or an absolute core.hooksPath) is
    # git-managed, not committed, and lives above/beside the repo — trust it and
    # just mkdir, never treating its ancestors (which we do not own) as suspect.
    if hooks_dir == root or root in hooks_dir.parents:
        ensure_real_dir(root, hooks_dir)
    else:
        hooks_dir.mkdir(parents=True, exist_ok=True)
    return hooks_dir


def _ensure_executable(hook_path: Path) -> None:
    """Add the user/group/other execute bits if the file is not executable."""
    if not hook_path.stat().st_mode & 0o111:
        hook_path.chmod(hook_path.stat().st_mode | 0o755)


def _refresh_existing_hook(hook_path: Path, block: str) -> bool:
    """Update a regular hook file in place; return True if its content changed.

    Replaces an existing biff block idempotently, or appends one to a foreign
    hook (coexistence). Always ensures the file stays executable.
    """
    content = _read_hook(hook_path)
    if _has_biff_block(content):
        new_content = _remove_biff_block(content) + block
        changed = new_content != content
        if changed:
            hook_path.write_text(new_content)
    else:
        hook_path.write_text(content.rstrip("\n") + "\n\n" + block)
        changed = True
    _ensure_executable(hook_path)
    return changed


def _deploy_one_hook(hook_path: Path, block: str) -> bool:
    """Deploy/refresh one hook file; return True if created or updated.

    Regular files only: a symlink at the path is replaced (never followed, so
    its target is never clobbered); a non-regular, non-symlink entry (e.g. a
    directory) is not ours and is left untouched.
    """
    if hook_path.is_symlink():
        hook_path.unlink()
    if is_regular_file(hook_path):
        return _refresh_existing_hook(hook_path, block)
    if hook_path.exists():
        return False  # non-regular entry (e.g. a directory) — not ours, skip
    hook_path.write_text(f"#!/usr/bin/env bash\n{block}")
    hook_path.chmod(0o755)
    return True


def remove_git_hooks(repo_root: Path | None = None) -> list[str]:
    """Remove biff dispatch lines from ``.git/hooks/``.

    For each hook in :data:`GIT_HOOKS` and :data:`_RETIRED_GIT_HOOKS`:
    - If the file has a biff block, removes it.
    - If the file becomes empty (only shebang + whitespace), deletes it.
    - If the file has other content, leaves it intact.

    Returns the names of the hooks cleaned up, and ``"<name> (left: <reason>)"``
    for a hook biff will not rewrite.
    """
    root = repo_root or find_git_root()
    if root is None:
        return []

    hooks_dir = resolve_hooks_dir(root)
    if hooks_dir is None or not hooks_dir.is_dir():
        return []

    return [
        entry
        for name in (*GIT_HOOKS, *_RETIRED_GIT_HOOKS)
        for entry in _outcome(name, name, partial(_strip_biff_block, hooks_dir / name))
    ]


def _strip_biff_block(hook_path: Path) -> bool:
    """Remove the biff block from one hook file; return True if it had one.

    Regular files only: a symlinked hook path is not ours — never follow it to
    read/rewrite/delete its target; a missing or non-file path has nothing of
    ours to remove.  A file left holding only a shebang is deleted.
    """
    if hook_path.is_symlink():
        _refuse_symlink_holding_block(hook_path)
        return False
    if not is_regular_file(hook_path):
        return False
    content = _read_hook(hook_path)
    if not _has_biff_block(content):
        return False
    cleaned = _remove_biff_block(content)
    if cleaned.strip() in _EMPTY_HOOK_BODIES:
        hook_path.unlink()
    else:
        hook_path.write_text(cleaned)
    return True


def check_git_hooks(repo_root: Path | None = None) -> list[str]:
    """Return the git hooks that need ``biff enable --scope project``.

    That is each hook biff should own but does not, then each retired hook that
    still holds biff's dispatcher, named ``"<name> (retired)"``.  A retired hook
    calls a ``biff hook`` command that no longer exists on every run, and its
    ``|| true`` hides the failure, so doctor is the only place it shows.
    """
    root = repo_root or find_git_root()
    if root is None:
        return list(GIT_HOOKS)

    hooks_dir = resolve_hooks_dir(root)
    if hooks_dir is None or not hooks_dir.is_dir():
        return list(GIT_HOOKS)

    # Regular files only: a symlinked hook path is not ours and must not be
    # followed to read an arbitrary target, so treat it (and any missing or
    # non-file path) as "not deployed".
    missing = [name for name in GIT_HOOKS if not _holds_biff_block(hooks_dir / name)]
    return missing + _retired_still_deployed(hooks_dir)


def _retired_still_deployed(hooks_dir: Path) -> list[str]:
    """Name each retired hook in *hooks_dir* that may still call biff."""
    return [
        finding
        for name in _RETIRED_GIT_HOOKS
        for finding in _retired_finding(name, hooks_dir / name)
    ]


def _retired_finding(name: str, hook_path: Path) -> list[str]:
    """Describe retired hook *name* if it may still run biff's dispatcher.

    ``"<name> (retired)"`` is fixed by ``biff enable``.  A hook enable will not
    rewrite (a symlink, a block with no end marker) or cannot read says so and
    asks for a hand edit, so doctor never repeats advice that cannot work.
    """
    if not (hook_path.is_symlink() or is_regular_file(hook_path)):
        return []
    try:
        if hook_path.is_symlink():
            _refuse_symlink_holding_block(hook_path)
            return []
        if not _has_biff_block(content := _read_hook(hook_path)):
            return []
        _remove_biff_block(content)
    except _UneditableHookError as exc:
        return [f"{name} (retired; {exc}; enable cannot fix this, edit it by hand)"]
    return [f"{name} (retired)"]
