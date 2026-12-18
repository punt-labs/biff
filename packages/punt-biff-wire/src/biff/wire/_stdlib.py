"""Stdlib-only helpers for lightweight hook execution.

This module contains functions extracted from heavier modules
(such as ``config``) that only need stdlib imports.
Hook entry points import from here to avoid pulling in pydantic,
nats, typer, and the full server dependency tree.

Every function in this module MUST use only stdlib imports.
Adding a third-party import here defeats the entire purpose.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
from pathlib import Path

from biff.wire import git_repo
from biff.wire._entry import Entry
from biff.wire.marker_paths import Scope, enabled_marker_path, scope_dir
from biff.wire.process_run import ProcessRun

_logger = logging.getLogger(__name__)

# ── Config helpers ───────────────────────────────────────────────────


def biff_on_path() -> bool:
    """Check whether the ``biff`` CLI is resolvable on ``PATH``.

    Guards the "no stale enabled tools" invariant (§2.11): a contributor
    who clones a marker-enabled repo without biff installed must get a
    graceful no-op, never a hook error or traceback.
    """
    return shutil.which("biff") is not None


def is_enabled(repo_root: Path | None) -> bool:
    """Check whether biff is enabled for the repo.

    The effective marker must enable this checkout and ``biff`` must be on
    ``PATH``. Only regular marker files count.

    Raises:
        OSError: A marker's directory cannot be searched.
    """
    if repo_root is None:
        return False
    return effective_marker(repo_root)[0] and biff_on_path()


def effective_marker(repo_root: Path) -> tuple[bool, Path]:
    """Return the activation decision and its deciding marker.

    Raises:
        OSError: A marker's directory cannot be searched.  That is not absence:
            reading it as "no marker" would turn biff off with nothing said.
    """
    shared = scope_dir(repo_root, Scope.PROJECT)
    local = scope_dir(repo_root, Scope.LOCAL)
    for active, marker in (
        (False, shared / "opt-out"),
        (False, local / "disabled"),
        (True, shared / "enabled"),
        (True, local / "enabled"),
    ):
        if Entry(marker).is_file:
            return active, marker
    return False, shared / "enabled"


def enablement_status(repo_root: Path) -> str:
    """Describe the effective marker and the separate shared guide.

    Raises:
        OSError: A marker's directory cannot be searched.
    """
    active, marker = effective_marker(repo_root)
    state = "enabled" if active else "off"
    suffix = ""
    if marker.name == "disabled" and Entry(enabled_marker_path(repo_root)).is_file:
        suffix = " (the shared guide still loads)"
    elif not Entry(marker).is_file:
        suffix = " (marker absent)"
    return f"Biff checkout: {state} — {marker.relative_to(repo_root)}{suffix}"


def ensure_real_dir(base: Path, target: Path) -> None:
    """Create *target* under *base*, refusing to follow symlinked components.

    ``Path.mkdir(parents=True)`` follows a symlink at any intermediate
    component, so a committed symlinked parent (e.g. a hostile ``.github`` or
    ``.punt-labs``) would redirect the subsequent write *outside* the repo.
    This validates and creates every component strictly **below** *base*: each
    one must be a real directory; a symlink occupying a component name is
    unlinked and replaced with a real directory, and a non-directory file
    raises ``NotADirectoryError``.

    *base* must already exist and is trusted as-is -- its own path may
    legitimately traverse symlinks outside our control (e.g. macOS
    ``/tmp`` -> ``/private/tmp``, a symlinked home), so those are neither
    inspected nor replaced. Only committed, in-repo components are policed.

    Each component is checked with a real parent chain (base is real, every
    prior component was just made real), so the guard is **not** defeated by a
    symlinked ancestor that already resolves to an existing path -- unlike an
    ``exists()`` short-circuit, which follows symlinks and would let the write
    escape. *target* must be *base* or a descendant of it.
    """
    for part in target.relative_to(base).parts:
        base = base / part
        if base.is_symlink():
            base.unlink()  # replace a symlinked component; never follow it
            base.mkdir()
        elif base.exists():
            if not base.is_dir():
                raise NotADirectoryError(f"{base} exists and is not a directory")
        else:
            base.mkdir()


def is_regular_file(path: Path) -> bool:
    """Accept only a regular file, never a symlink or directory.

    ``Path.is_file()`` follows symlinks, so a symlinked hook or workflow path
    would report ``True`` and any read/write/remove would operate on the link's
    target. Guarding every such operation with this predicate keeps biff from
    following a committed symlink to an arbitrary file: a symlinked artifact is
    treated as "not ours" (absent) rather than read, overwritten, or deleted.
    """
    return path.is_file() and not path.is_symlink()


def write_enabled_marker(repo_root: Path) -> Path:
    """Create the committed enablement marker, returning its path.

    Writes an empty regular file at ``.punt-labs/biff/enabled``.  Parent
    directories are created via :func:`ensure_real_dir` (rooted at
    *repo_root*) so a committed symlinked parent cannot redirect the write
    outside the repo, and if a symlink already occupies the marker path it is
    removed first, so the result is always a regular file that
    :func:`is_enabled` recognizes.
    """
    marker = enabled_marker_path(repo_root)
    ensure_real_dir(repo_root, marker.parent)
    if marker.is_symlink():
        marker.unlink()
    if not Entry(marker).is_file:
        marker.touch()
    return marker


# ── Bead helpers ─────────────────────────────────────────────────────

_BEAD_ID_RE = re.compile(r"^[a-z]+-[a-z0-9]{2,4}$")

type _Json = dict[str, object] | list[object] | str | int | float | bool | None
"""Any value ``json.loads`` can return; ``None`` is JSON ``null``."""


def expand_bead_id(message: str) -> str:
    """Expand a bare bead ID to ``<id>: <title>`` if possible.

    If the message matches the bead ID pattern and ``bd`` can resolve
    the title, returns the expanded form.  Otherwise returns the
    original message unchanged.
    """
    if not _BEAD_ID_RE.fullmatch(message):
        return message
    try:
        result = ProcessRun(
            ["bd", "show", message, "--json", "-q"], timeout=5
        ).capture_text()
        if result.returncode != 0:
            return message  # bd does not know this ID
        title = _title_of(json.loads(result.stdout))
    except FileNotFoundError:
        return message  # bd is not installed
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        _logger.warning("bd could not expand %s: %s", message, exc)
        return message
    return f"{message}: {title}" if title else message


def _title_of(records: _Json) -> str:
    """Return the title in ``bd show --json`` records; ``""`` if there are none.

    Raises:
        ValueError: The records carry no title.
    """
    match records:
        case [{"title": str(title)}, *_] if title:
            return title
        case []:
            return ""  # bd has no record by this ID
        case _:
            msg = f"no title in {records!r:.200}"
            raise ValueError(msg)


# ── Data directory ──────────────────────────────────────────────────


def biff_data_dir() -> Path:
    """Root data directory: ``~/.punt-labs/biff/``."""
    return Path.home() / ".punt-labs" / "biff"


BIFF_DATA_DIR = biff_data_dir()

_HOME_SUBDIRS = ("active", "current", "logs", "sessions", "unread")


def provision_home() -> Path:
    """Create ``~/.punt-labs/biff/`` and its required subdirectories.

    Idempotent: existing directories and their contents are left untouched,
    so repeating ``biff install`` never discards data.  Every directory is
    private (``0700``), tightened if it already exists.

    Raises:
        OSError: An entry is a symlink (its target's permissions are not biff's
            to judge or change), or a directory cannot be created.
    """
    root = biff_data_dir()
    for path in (root, *(root / name for name in _HOME_SUBDIRS)):
        if path.is_symlink():
            msg = f"refusing symlinked biff home entry {path}"
            raise OSError(msg)
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.chmod(0o700)
    return root


# ── Session lifecycle helpers ────────────────────────────────────────


def active_dir() -> Path:
    """Active session directory: ``~/.punt-labs/biff/active/``."""
    return biff_data_dir() / "active"


# ── Lux helpers ─────────────────────────────────────────────────────


def _main_checkout(repo_root: Path) -> Path:
    """Resolve the main checkout for a worktree, if it has one."""
    if not (repo_root / ".git").is_file():
        return repo_root
    try:
        result = git_repo.git_query(repo_root, "worktree", "list", "--porcelain", "-z")
    except (OSError, subprocess.TimeoutExpired) as exc:
        # Falling back to the worktree root usually reads Lux as off; say why.
        _logger.warning("cannot find the main checkout of %s: %s", repo_root, exc)
        return repo_root
    head, _, attributes = os.fsdecode(result.stdout).partition("\0")
    if result.returncode != 0 or not head.startswith("worktree "):
        _logger.warning(
            "cannot find the main checkout of %s: git exited %d: %s",
            repo_root,
            result.returncode,
            os.fsdecode(result.stderr).strip(),
        )
        return repo_root
    if attributes.startswith("bare\0"):
        return repo_root  # a bare main repository has no checkout to read
    return Path(head.removeprefix("worktree "))


def is_lux_enabled(repo_root: Path) -> bool:
    """Check whether lux display mode is enabled in the checkout at *repo_root*.

    Reads Lux's personal preference in the main checkout.
    Returns ``False`` if the file is absent, malformed, unreadable, or
    display is off. A file that exists but cannot be read or sets no display
    is logged, since from outside it looks like "off".

    Uses only stdlib — safe for hook entry points and lightweight callers.
    """
    main = _main_checkout(repo_root)
    config = main / ".punt-labs" / "local" / "lux" / "display.local.md"
    try:
        text = config.read_text(encoding="utf-8")
    except FileNotFoundError:
        return False
    except (OSError, UnicodeError) as exc:
        _logger.warning("cannot read the Lux display preference %s: %s", config, exc)
        return False
    if (setting := _display_setting(text)) is None:
        _logger.warning("the Lux display preference %s sets no display", config)
        return False
    return setting == "y"


def _display_setting(text: str) -> str | None:
    """Return the ``display`` value of YAML frontmatter; ``None`` if it sets none.

    The frontmatter sits between two ``---`` lines and holds a ``display: "y"`` line.
    """
    if not text.startswith("---") or (end := text.find("---", 3)) == -1:
        return None
    for line in text[3:end].splitlines():
        key, colon, value = line.partition(":")
        if colon and key.strip() == "display":
            return value.strip().strip("\"'")
    return None
