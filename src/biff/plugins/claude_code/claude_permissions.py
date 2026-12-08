"""biff's allow and ask rules in a project's ``.claude/settings.json``.

``biff enable`` is the operator's explicit opt-in, so it -- not plugin startup
-- grants Claude Code permission to call biff's MCP tools and slash commands
without a prompt. The rules land in the enabled repo's
``<repo>/.claude/settings.json`` only, never the user-global
``~/.claude/settings.json``, and ``biff disable`` removes exactly the same set
(punt-kit ``permissions.md`` §6). The ``biff-dev`` plugin's rules are never
granted: maintainers add them by hand.
"""

from __future__ import annotations

import contextlib
import errno
import fcntl
import json
import os
import secrets
import stat
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Final, Self, final

from biff._enablement_rollback import ActivationWrites
from biff.plugins.claude_code.permission_change import SETTINGS_FILE, PermissionChange
from biff.plugins.claude_code.settings_rules import SettingsRules

if TYPE_CHECKING:
    from collections.abc import Generator, Iterable

__all__ = ["BIFF_RULES", "ProjectPermissions"]

# Broad allow per surface with exact ask carve-outs (permissions.md §6): ask
# beats allow, so the machine- and repo-mutating verbs keep prompting while new
# safe commands, MCP tools and skills work without a rule update.
# Each mutating verb gets two rules, ``biff V`` and ``biff V:*``, covering the
# bare verb and the verb with arguments. There is deliberately no rule for a
# global option before the verb: a mid-pattern ``*`` matches any text, so no
# glob can tell ``biff --quiet uninstall`` from ``biff --quiet wall enable``,
# whose message merely names a verb. Read-only ``biff --version`` and
# ``biff --help`` therefore fall through to the allow rule. Enable adds every
# missing member; disable removes these exact values.
_ASK_VERBS: Final = (
    "install",
    "uninstall",
    "install-statusline",
    "uninstall-statusline",
    "enable",
    "disable",
    "mcp",
    "hook",
)
BIFF_RULES: Final[dict[str, tuple[str, ...]]] = {
    "allow": ("Bash(biff:*)", "mcp__plugin_biff_tty__*", "Skill(biff:*)"),
    "ask": tuple(
        f"Bash(biff {verb}{suffix})" for verb in _ASK_VERBS for suffix in ("", ":*")
    ),
}

_NEW_FILE_MODE: Final = 0o644
_NOFOLLOW: Final = os.O_NOFOLLOW | os.O_CLOEXEC


@final
class ProjectPermissions:
    """Add or remove :data:`BIFF_RULES` in one repo's ``.claude/settings.json``.

    Every filesystem step runs relative to a ``.claude`` directory descriptor
    opened with ``O_NOFOLLOW``, so a symlinked ``.claude/``, ``settings.json``
    or lock file -- or one swapped in mid-run -- cannot redirect the write out
    of the repo. The read-modify-write holds the tool-agnostic
    ``.settings.json.punt-import.lock`` (other punt tools edit the same file;
    it is opened without truncation), appends in rule order without reordering
    existing entries, and does not write when nothing changes. Every other key
    and rule in the file is preserved.
    """

    __slots__ = ("_root", "_settings")

    _root: Path
    _settings: str

    def __new__(cls, root: Path, *, local: bool = False) -> Self:
        """Create a permission manager for the repository."""
        self = super().__new__(cls)
        self._root = root
        self._settings = "settings.local.json" if local else SETTINGS_FILE
        return self

    def grant(self) -> PermissionChange:
        """Append each missing biff rule; return the added."""
        return self._update(self._root, BIFF_RULES, add=True)

    def _undo(self, added: tuple[str, ...], removed: tuple[str, ...]) -> None:
        """Take *added* rules back out and put *removed* ones back, by rule.

        Raises:
            ValueError: A settings file refuses the edit.
        """
        failures: list[PermissionChange] = []
        if added:
            failures.append(self.revoke(added))
        if removed:
            tiers = {
                tier: tuple(r for r in removed if r in owned)
                for tier, owned in BIFF_RULES.items()
            }
            failures.append(self._update(self._root, tiers, add=True))
        errors = list(dict.fromkeys(f.error for f in failures if f.error))
        if errors:
            raise ValueError("; ".join(errors))

    def revoke(self, rules: Iterable[str] | None = None) -> PermissionChange:
        """Remove *rules* (default: every biff rule); return them."""
        if rules is None:
            return self._update(
                self._root,
                BIFF_RULES,
                add=False,
            )
        selected = set(rules)
        return self._update(
            self._root,
            {
                tier: tuple(r for r in owned if r in selected)
                for tier, owned in BIFF_RULES.items()
            },
            add=False,
        )

    def _update(
        self,
        root: Path,
        rules: dict[str, tuple[str, ...]],
        *,
        add: bool,
    ) -> PermissionChange:
        """Apply the grant or revoke under the lock, reporting any refusal."""
        if root.resolve() == Path.home().resolve():
            return PermissionChange.refused(
                "the repo is the home directory, whose .claude/settings is user-global",
                self._settings,
            )
        if not any(rules.values()):
            return PermissionChange()
        try:
            with self._claude_dir(create=add) as dir_fd:
                if dir_fd is None:
                    return PermissionChange()
                changed = self._locked_apply(dir_fd, rules, add=add)
                return PermissionChange(changed=changed, settings=self._settings)
        except ValueError as exc:
            return PermissionChange.refused(
                str(exc).replace(SETTINGS_FILE, self._settings), self._settings
            )
        except OSError as exc:
            return PermissionChange.refused(
                exc.strerror or type(exc).__name__, self._settings
            )

    @staticmethod
    def _refuse_link(exc: OSError, name: str) -> ValueError:
        """Translate an ``O_NOFOLLOW`` refusal into a user-facing reason."""
        if exc.errno == errno.ELOOP:
            return ValueError(f"{name} is a symlink; refusing to edit through it")
        if exc.errno == errno.ENOTDIR:
            return ValueError(f"{name} is not a directory")
        raise exc

    @contextlib.contextmanager
    def _claude_dir(self, *, create: bool) -> Generator[int | None]:
        """Yield the pinned ``.claude`` descriptor (``None`` if absent); close both."""
        root_fd = os.open(self._root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            dir_fd = ProjectPermissions._open_claude_dir(root_fd, create=create)
            try:
                yield dir_fd
            finally:
                if dir_fd is not None:
                    os.close(dir_fd)
        finally:
            os.close(root_fd)

    @staticmethod
    def _open_claude_dir(root_fd: int, *, create: bool) -> int | None:
        """Open ``.claude`` without following a link; ``None`` if absent on revoke."""
        if create:
            with contextlib.suppress(FileExistsError):
                os.mkdir(".claude", 0o755, dir_fd=root_fd)
        flags = os.O_RDONLY | os.O_DIRECTORY | _NOFOLLOW
        try:
            return os.open(".claude", flags, dir_fd=root_fd)
        except FileNotFoundError:
            if create:
                raise
            return None
        except OSError as exc:
            # Linux reports O_DIRECTORY|O_NOFOLLOW on a link as ENOTDIR, not ELOOP.
            if stat.S_ISLNK(
                os.stat(".claude", dir_fd=root_fd, follow_symlinks=False).st_mode
            ):
                exc.errno = errno.ELOOP
            raise ProjectPermissions._refuse_link(exc, ".claude") from exc

    def _locked_apply(
        self,
        dir_fd: int,
        rules: dict[str, tuple[str, ...]],
        *,
        add: bool,
    ) -> tuple[str, ...]:
        """Run :func:`_apply` holding the shared lock in ``.claude``."""
        if not add and not self._exists(dir_fd, self._settings):
            return ()
        # Refuse a bad file before creating the lock, so a refusal leaves nothing
        # behind; the locked pass below re-validates.
        settings = self._read(dir_fd, self._settings)[0]
        for tier in rules:
            SettingsRules.rule_list(settings, tier, create=False)
        lock_name = f".{self._settings}.punt-import.lock"
        claude = self._root / ".claude"
        try:
            lock = os.open(
                lock_name, os.O_RDWR | os.O_CREAT | _NOFOLLOW, 0o600, dir_fd=dir_fd
            )
        except OSError as exc:
            raise self._refuse_link(exc, f".claude/{lock_name}") from exc
        try:
            if not stat.S_ISREG(os.fstat(lock).st_mode):
                msg = f".claude/{lock_name} is not a regular file"
                raise ValueError(msg)
            fcntl.flock(lock, fcntl.LOCK_EX)
            with ActivationWrites.capture_locked(claude / self._settings) as capture:
                changed = self._apply(dir_fd, rules, add=add)
                capture.on_edit(
                    partial(self._undo, changed if add else (), () if add else changed)
                )
                return changed
        finally:
            os.close(lock)

    @staticmethod
    def _exists(dir_fd: int, name: str) -> bool:
        try:
            os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
        except FileNotFoundError:
            return False
        return True

    def _apply(
        self,
        dir_fd: int,
        rules: dict[str, tuple[str, ...]],
        *,
        add: bool,
    ) -> tuple[str, ...]:
        """Edit each tier's list in place and write it back if it changed.

        Return the rules added or removed as asked.
        """
        settings, mode = self._read(dir_fd, self._settings)
        changed: tuple[str, ...] = ()
        for tier, owned in rules.items():
            have = SettingsRules.rule_list(settings, tier, create=add)
            changed += SettingsRules.edit(have, owned, add=add)
        if changed:
            self._write(dir_fd, json.dumps(settings, indent=2) + "\n", mode)
        return changed

    @staticmethod
    def _read(dir_fd: int, name: str = SETTINGS_FILE) -> tuple[dict[str, object], int]:
        """Return the parsed settings and file mode; ``{}`` when absent.

        Refuses a symlink, a non-regular file, and a non-object.
        """
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | _NOFOLLOW, dir_fd=dir_fd)
        except FileNotFoundError:
            return {}, _NEW_FILE_MODE
        except OSError as exc:
            raise ProjectPermissions._refuse_link(exc, name) from exc
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode):
                msg = ".claude/settings.json is not a regular file"
                raise ValueError(msg)
            raw = handle.read()
        return SettingsRules.parse(raw), stat.S_IMODE(info.st_mode)

    def _write(self, dir_fd: int, text: str, mode: int) -> None:
        """Replace ``settings.json`` atomically inside the pinned ``.claude``."""
        tmp = f".{self._settings}.{secrets.token_hex(8)}.tmp"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NOFOLLOW
        fd = os.open(tmp, flags, 0o600, dir_fd=dir_fd)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(text)
                handle.flush()
                os.fchmod(handle.fileno(), mode)
                os.fsync(handle.fileno())
            os.replace(tmp, self._settings, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp, dir_fd=dir_fd)
            raise
