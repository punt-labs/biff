"""Git ignore preflight for local checkout activation."""

from __future__ import annotations

import fcntl
import os
from dataclasses import dataclass
from subprocess import TimeoutExpired
from typing import TYPE_CHECKING

from biff.wire.git_repo import git_query

if TYPE_CHECKING:
    from pathlib import Path
    from subprocess import CompletedProcess

LOCK_IGNORE_RULE = ".*.punt-import.lock"
IGNORE_RULES = (
    ".punt-labs/**/*.local.*",
    ".punt-labs/local/",
    "CLAUDE.local.md",
    ".claude/settings.local.json",
    LOCK_IGNORE_RULE,
)


@dataclass(frozen=True, slots=True)
class PersonalTargets:
    """Keep personal activation artifacts out of Git's index."""

    root: Path

    def verify(self, *targets: Path) -> None:
        """Check the index and both paths before making personal writes."""
        root = self.root.resolve()
        candidates = {
            self._untracked(root, target, path)
            for target in targets
            for path in (target, target.resolve())
        }
        self._verify_ignored(candidates)

    def _untracked(self, root: Path, target: Path, path: Path) -> str:
        if not path.is_relative_to(root):
            msg = f"Personal target {target} resolves outside the checkout"
            raise ValueError(msg)
        relative = path.relative_to(root).as_posix()
        tracked = self._git("ls-files", "--", f":(literal){relative}")
        if tracked.returncode != 0:
            msg = f"Cannot check whether personal target is tracked: {relative}"
            raise ValueError(msg)
        if tracked.stdout:
            msg = f"Personal target is tracked: {relative}"
            raise ValueError(msg)
        return relative

    def _verify_ignored(self, candidates: set[str]) -> None:
        missing = {path for path in candidates if not self._ignored(path)}
        if missing:
            self._install_excludes()
        for relative in sorted(missing):
            if not self._ignored(relative):
                msg = f"Personal target is not ignored: {relative}"
                raise ValueError(msg)

    def _ignored(self, path: str) -> bool:
        return self._git("check-ignore", "-q", "--", path).returncode == 0

    def _git(self, *args: str) -> CompletedProcess[bytes]:
        try:
            return git_query(self.root, *args)
        except TimeoutExpired as exc:
            msg = f"Git {args[0]} timed out while checking local Biff paths; try again."
            raise ValueError(msg) from exc

    def _install_excludes(self) -> None:
        result = self._git("rev-parse", "--git-path", "info/exclude")
        if result.returncode != 0 or not result.stdout:
            msg = "Cannot resolve Git's local info/exclude file"
            raise ValueError(msg)
        exclude = self.root / os.fsdecode(result.stdout.removesuffix(b"\n"))
        exclude.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(
            exclude, os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o644
        )
        with os.fdopen(fd, "a+b") as file:
            fcntl.flock(file, fcntl.LOCK_EX)
            file.seek(0)
            old = file.read()
            file.write(self._missing_rules(old))

    @staticmethod
    def _missing_rules(old: bytes) -> bytes:
        existing = set(old.splitlines())
        rules = [os.fsencode(rule) for rule in IGNORE_RULES]
        missing = [rule for rule in rules if rule not in existing]
        if not missing:
            return b""
        prefix = b"\n" if old and not old.endswith(b"\n") else b""
        return prefix + b"\n".join(missing) + b"\n"
