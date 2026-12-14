"""Git repository helpers that need only the standard library.

Hook entry points import from here to avoid pulling in pydantic, nats, typer
and the full server dependency tree, so every import in this module is stdlib.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
from pathlib import Path

from biff.marker_paths import Scope, scope_dir

logger = logging.getLogger(__name__)

# ── Git helpers ──────────────────────────────────────────────────────


def yaml_config_dir(repo_root: Path) -> Path:
    """Return ``.punt-labs/biff/`` inside *repo_root*."""
    return scope_dir(repo_root, Scope.PROJECT)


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
