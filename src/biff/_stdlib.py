"""Stdlib-only helpers for lightweight hook execution.

This module contains functions extracted from heavier modules
(``config``, ``server.tools.plan``) that only need stdlib imports.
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
import stat
import subprocess
from enum import StrEnum
from pathlib import Path
from typing import cast

logger = logging.getLogger(__name__)

# ── Git helpers ──────────────────────────────────────────────────────


def find_git_root(start: Path | None = None) -> Path | None:
    """Walk up from *start* (default: cwd) to find the git repo root."""
    path = (start or Path.cwd()).resolve()
    for parent in (path, *path.parents):
        if (parent / ".git").exists():
            return parent
    return None


_SLUG_RE = re.compile(
    r"(?:https://git-manager\.devin\.ai/proxy/github\.com/"
    r"|(?:https?|ssh)://"
    r"(?!(?:[^/@]+@)?(?i:git-manager\.devin\.ai)(?::\d+)?/proxy/)[^/]+/"
    r"|[^@/]+@[^:/]+:)([^/]+/[^/]+)"
)


def _parse_repo_slug(url: str) -> str | None:
    """Extract ``owner/repo`` from a git remote URL.

    Supports scp-style SSH (``git@host:owner/repo``), scheme-based SSH
    (``ssh://git@host/owner/repo``, with optional port), and HTTPS.
    The Devin Git proxy's GitHub route is treated as the underlying HTTPS
    remote. Other nested paths (e.g. ``gitlab.com/group/sub/repo``) are rejected.
    """
    match = _SLUG_RE.fullmatch(url.removesuffix(".git"))
    return match[1] if match else None


def get_repo_slug(repo_root: Path) -> str | None:
    """Resolve ``owner/repo`` from the origin remote.

    The raw fetch URL is parsed first: it is the canonical clone URL even
    when ``url.<base>.insteadOf`` rewrites it (an agent container rewrites
    github remotes through a gateway whose URL carries an extra route
    segment that would hide the slug).  Only when the raw value does not
    parse (a shorthand such as ``gh:owner/repo``) is the expanded
    ``git remote get-url origin`` run and parsed.

    Returns ``None`` when git is unavailable, no remote exists (git exits
    non-zero with empty stdout), or neither URL parses to a two-part slug.
    """
    raw = _raw_origin_url(repo_root)
    return _parse_repo_slug(raw) or _parse_repo_slug(
        _first_non_empty(_git_lines(repo_root, "remote", "get-url", "origin"))
    )


def _raw_origin_url(repo_root: Path) -> str:
    """Return the first usable raw ``remote.origin.url`` value, without rewrites.

    An empty entry means different things to different Git versions: Git 2.43
    keeps the earlier entries, Git 2.56 treats it as a reset.  So when the
    list holds an empty entry, Git's own effective list (``remote get-url
    --all``, which counts the entries that survive) decides how many trailing
    raw entries count.  Without an empty entry the versions cannot differ.
    """
    raw = _git_lines(repo_root, "config", "--get-all", "remote.origin.url")
    if "" in raw:
        effective = len(_git_lines(repo_root, "remote", "get-url", "--all", "origin"))
        raw = raw[max(len(raw) - effective, 0) :]
    return _first_non_empty(raw)


def _first_non_empty(lines: list[str]) -> str:
    """Return the first non-empty line, or ``""`` when there is none."""
    return next((line for line in lines if line), "")


def _git_lines(repo_root: Path, *args: str) -> list[str]:
    """Return the stdout lines of ``git -C repo_root *args``; ``[]`` on any failure."""
    try:
        result = git_query(repo_root, *args)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return os.fsdecode(result.stdout).splitlines()


def git_query(repo_root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    """Run a read-only Git query from *repo_root*, preserving raw path bytes."""
    return subprocess.run(  # noqa: S603
        ["git", "-C", str(repo_root), *args],  # noqa: S607
        capture_output=True,
        check=False,
        timeout=5,
    )


def display_repo_name(name: str) -> str:
    """Convert a sanitized repo name back to display form.

    Reverses the first ``__`` → ``/`` from :func:`sanitize_repo_name`
    so ``"punt-labs__biff"`` displays as ``"punt-labs/biff"``.
    Returns *name* unchanged when no ``__`` is present.

    Note: the round-trip is lossy — a repo name that legitimately
    contains ``__`` would be misinterpreted as an owner/repo separator.
    """
    return name.replace("__", "/", 1) if name else name


def sanitize_repo_name(name: str) -> str:
    """Sanitize a repo name or slug for use in NATS resource names.

    NATS bucket names allow ASCII alphanumeric, dash, and underscore
    only.  Subject dots are level separators; wildcards (``*``, ``>``)
    are reserved.  Slashes become double underscores (``__``) to mark
    the owner/repo boundary without colliding with underscores in repo
    names; dots become dashes; spaces become dashes; non-ASCII and
    remaining special characters are stripped.

    Raises ``SystemExit`` if the result is empty — a repo name that
    sanitizes to nothing would silently share a NATS namespace with
    other unusable names, causing the exact collision this function
    exists to prevent.
    """
    clean = name.replace("/", "__").replace(".", "-").replace(" ", "-")
    sanitized = "".join(c for c in clean if (c.isascii() and c.isalnum()) or c in "-_")
    if not sanitized:
        raise SystemExit(
            f"Repo name {name!r} contains no usable characters after sanitization.\n"
            "Rename the directory to include ASCII letters or digits."
        )
    return sanitized


def get_repo_common_root(cwd: str | None = None) -> str:
    """Return the parent of ``git rev-parse --git-common-dir``'s output.

    Unifies a repo's main checkout and every linked worktree to the same
    absolute path -- unlike ``git rev-parse --show-toplevel``, which
    reports the *nearest* worktree root and treats each linked worktree
    as its own isolated repo.  Resolved against *cwd* when given, so a
    caller can thread a hook's own delivered ``cwd`` (e.g. a dispatched
    subagent's ``PreToolUse`` payload) instead of trusting the calling
    process's ambient working directory, which does not always reflect
    which worktree the invoking session actually believes itself to be
    in.  Falls back to the process's own cwd when *cwd* is omitted.
    Returns ``""`` on any git failure (not a repo, git unavailable,
    timeout) -- callers degrade gracefully on an empty root, matching
    every other git-shellout helper in this module.

    Failure modes are named in the log so an operator can trace a
    cross-repo hint-bucket collision back to a root-resolution outage
    rather than treating it as a marker-file bug (DES-054 amendment
    "root-resolution failure -- fail-open with observability").  Missing
    git is debug (the common benign case on a fresh machine); every
    other failure -- timeout, non-zero git exit, OS error -- is warning
    with the specific reason and git's ``stderr`` included.
    """
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--git-common-dir"],  # noqa: S607
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
            cwd=cwd or None,
        )
    except FileNotFoundError:
        logger.debug("git not on PATH; repo-common-root unresolved (cwd=%s)", cwd)
        return ""
    except subprocess.TimeoutExpired:
        logger.warning(
            "git rev-parse timed out after 5s; repo-common-root unresolved (cwd=%s)",
            cwd,
        )
        return ""
    except OSError:
        logger.warning(
            "git rev-parse failed with OSError; repo-common-root unresolved (cwd=%s)",
            cwd,
            exc_info=True,
        )
        return ""
    if result.returncode != 0:
        logger.warning(
            "git rev-parse exited %d; repo-common-root unresolved (cwd=%r)",
            result.returncode,
            cwd,
        )
        return ""
    common_dir = Path(result.stdout.strip())
    if not common_dir.is_absolute():
        common_dir = Path(cwd or Path.cwd()) / common_dir
    return str(common_dir.resolve().parent)


def get_repo_owner(repo_root: Path) -> str | None:
    """Extract the repo owner from the git remote URL.

    Reuses :func:`get_repo_slug` and :func:`sanitize_repo_name` so
    no new URL parsing is introduced.  Returns ``None`` when the
    remote is missing, unparseable, or has nested paths (e.g. GitLab
    groups).

    Raises :class:`SystemExit` via :func:`sanitize_repo_name` if the
    owner contains characters that do not produce a NATS-safe name.
    """
    slug = get_repo_slug(repo_root)
    if slug is None:
        return None
    owner, _, _ = slug.partition("/")
    return sanitize_repo_name(owner) if owner else None


# ── Config helpers ───────────────────────────────────────────────────


def yaml_config_dir(repo_root: Path) -> Path:
    """Return ``.punt-labs/biff/`` inside *repo_root*."""
    return repo_root / ".punt-labs" / "biff"


class Scope(StrEnum):
    """The deployment scope of an explicit repository toggle."""

    PROJECT = "project"
    LOCAL = "local"


def scope_dir(repo_root: Path, scope: Scope) -> Path:
    """Return the shared or checkout-private biff directory."""
    return (
        yaml_config_dir(repo_root)
        if scope == Scope.PROJECT
        else repo_root / ".punt-labs" / "local" / "biff"
    )


def enabled_marker_path(repo_root: Path) -> Path:
    """Path to the committed enablement marker ``.punt-labs/biff/enabled``.

    Enablement is repo policy (tool-enable-disable.md §2.7): the marker
    is a git-tracked file that travels with the repo, not a per-user
    setting.  Its presence is the single source of truth for "biff is
    on for this repo."
    """
    return yaml_config_dir(repo_root) / "enabled"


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
    """
    if repo_root is None:
        return False
    return effective_marker(repo_root)[0] and biff_on_path()


def effective_marker(repo_root: Path) -> tuple[bool, Path]:
    """Return the activation decision and its deciding marker."""
    shared = scope_dir(repo_root, Scope.PROJECT)
    local = scope_dir(repo_root, Scope.LOCAL)
    for active, marker in (
        (False, shared / "opt-out"),
        (False, local / "disabled"),
        (True, shared / "enabled"),
        (True, local / "enabled"),
    ):
        if is_regular_file(marker):
            return active, marker
    return False, shared / "enabled"


def enablement_status(repo_root: Path) -> str:
    """Describe the effective marker and the separate shared guide."""
    active, marker = effective_marker(repo_root)
    state = "enabled" if active else "off"
    suffix = ""
    if marker.name == "disabled" and is_regular_file(enabled_marker_path(repo_root)):
        suffix = " (the shared guide still loads)"
    elif not is_regular_file(marker):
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


def exists_nofollow(path: Path) -> bool:
    """Return whether *path* names an entry, without following a final symlink.

    Unlike ``Path.exists(follow_symlinks=False)``, which answers ``False`` for
    any ``OSError`` on Python 3.14, only a missing entry or a missing parent
    reads as absent. An unreadable parent directory raises ``PermissionError``,
    so a caller never mistakes "cannot see it" for "not there".

    Raises:
        OSError: The filesystem could not answer, for a reason other than absence.
    """
    return _lstat_mode(path) is not None


def is_file_nofollow(path: Path) -> bool:
    """Return whether *path* is a regular file, never a symlink to one.

    Raises:
        OSError: The filesystem could not answer, for a reason other than absence.
    """
    mode = _lstat_mode(path)
    return mode is not None and stat.S_ISREG(mode)


def _lstat_mode(path: Path) -> int | None:
    try:
        return os.lstat(path).st_mode
    except (FileNotFoundError, NotADirectoryError):
        return None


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
    if not marker.is_file():
        marker.touch()
    return marker


def remove_enabled_marker(repo_root: Path) -> None:
    """Delete the enablement marker if present (idempotent)."""
    enabled_marker_path(repo_root).unlink(missing_ok=True)


# ── Bead helpers ─────────────────────────────────────────────────────

_BEAD_ID_RE = re.compile(r"^[a-z]+-[a-z0-9]{2,4}$")


def expand_bead_id(message: str) -> str:
    """Expand a bare bead ID to ``<id>: <title>`` if possible.

    If the message matches the bead ID pattern and ``bd`` can resolve
    the title, returns the expanded form.  Otherwise returns the
    original message unchanged.
    """
    if not _BEAD_ID_RE.fullmatch(message):
        return message
    try:
        result = subprocess.run(  # noqa: S603
            ["bd", "show", message, "--json", "-q"],  # noqa: S607
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        if result.returncode != 0:
            return message
        data = json.loads(result.stdout)
        if isinstance(data, list) and data:
            items = cast("list[object]", data)
            first = items[0]
            if isinstance(first, dict):
                rec = cast("dict[str, object]", first)
                title = rec.get("title", "")
                if isinstance(title, str) and title:
                    return f"{message}: {title}"
    except (
        FileNotFoundError,
        json.JSONDecodeError,
        subprocess.TimeoutExpired,
        OSError,
    ):
        pass
    return message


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


def remove_active_session(session_key: str) -> None:
    """Remove the active session marker on shutdown."""
    safe = session_key.replace(":", "-")
    (active_dir() / safe).unlink(missing_ok=True)


def sentinel_dir(repo_name: str) -> Path:
    """Sentinel directory for a repo: ``~/.punt-labs/biff/sentinels/{repo_name}/``."""
    return biff_data_dir() / "sentinels" / repo_name


# ── Lux helpers ─────────────────────────────────────────────────────


def _main_checkout(repo_root: Path) -> Path:
    """Resolve the main checkout for a worktree, if it has one."""
    if not (repo_root / ".git").is_file():
        return repo_root
    try:
        result = git_query(repo_root, "worktree", "list", "--porcelain", "-z")
    except (OSError, subprocess.TimeoutExpired):
        return repo_root
    head, _, attributes = os.fsdecode(result.stdout).partition("\0")
    if (
        result.returncode != 0
        or not head.startswith("worktree ")
        or attributes.startswith("bare\0")
    ):
        return repo_root
    return Path(head.removeprefix("worktree "))


def is_lux_enabled(repo_root: Path | None = None) -> bool:
    """Check whether lux display mode is enabled.

    Reads Lux's personal preference in the main checkout before legacy config.
    Returns ``False`` if the file is absent, malformed, or display is off.

    Uses only stdlib — safe for hook entry points and lightweight callers.
    """
    if repo_root is None:
        repo_root = find_git_root()
    if repo_root is None:
        return False
    main = _main_checkout(repo_root)
    local = main / ".punt-labs" / "local" / "lux" / "display.local.md"
    legacy = repo_root / ".punt-labs" / "lux.md"
    config = (
        local
        if local.exists()
        else (legacy if legacy.exists() else main / ".punt-labs" / "lux.md")
    )
    try:
        text = config.read_text()
        # Parse YAML frontmatter: ---\ndisplay: "y"\n---
        if not text.startswith("---"):
            return False
        end = text.find("---", 3)
        if end == -1:
            return False
        frontmatter = text[3:end]
        for line in frontmatter.splitlines():
            stripped = line.strip()
            if stripped.startswith("display:"):
                value = stripped.split(":", 1)[1].strip().strip('"').strip("'")
                return value == "y"
    except (OSError, UnicodeError):
        pass
    return False
