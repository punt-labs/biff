"""biff's allow and ask rules in a project's ``.claude/settings.json``.

``biff enable`` is the operator's explicit opt-in, so it -- not plugin startup
-- grants Claude Code permission to call biff's MCP tools and slash commands
without a prompt. Turning biff on or off never asks: there is no ``ask`` rule
for ``enable`` or ``disable``. The rules land in the settings file of the scope,
``<repo>/.claude/settings.json`` or ``settings.local.json``, never the
user-global ``~/.claude/settings.json``. ``biff disable`` removes exactly the
granted set, and both verbs remove :data:`RETIRED_RULES` (punt-kit
``permissions.md`` PERM-14). The ``biff-dev`` plugin's rules are never granted:
maintainers add them by hand.
"""

from __future__ import annotations

import contextlib
import errno
import fcntl
import json
import os
import secrets
import stat
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Final, Self, final

from biff.claude_code.permission_change import SETTINGS_FILE, PermissionChange
from biff.claude_code.settings_rules import SettingsRules
from biff.harness.rollback import ActivationWrites

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Generator, Mapping

__all__ = ["BIFF_RULES", "RETIRED_RULES", "ProjectPermissions"]


def _verb_rules(*verbs: str) -> tuple[str, ...]:
    """Return ``Bash(biff V)`` and ``Bash(biff V:*)``: bare and with arguments."""
    return tuple(f"Bash(biff {v}{suffix})" for v in verbs for suffix in ("", ":*"))


# Broad allow per surface with exact ask carve-outs (permissions.md PERM-14): ask
# beats allow, so the verbs that change the machine keep prompting while new safe
# commands, MCP tools and skills work without a rule update. There is
# deliberately no rule for a global option before the verb: a mid-pattern ``*``
# matches any text, so no glob can tell ``biff --quiet uninstall`` from
# ``biff --quiet wall install``, whose message merely names a verb. Read-only
# ``biff --version`` and ``biff --help`` therefore fall through to the allow rule.
BIFF_RULES: Final[dict[str, tuple[str, ...]]] = {
    "allow": ("Bash(biff:*)", "mcp__plugin_biff_tty__*", "Skill(biff:*)"),
    "ask": _verb_rules(
        "install",
        "uninstall",
        "install-statusline",
        "uninstall-statusline",
        "mcp",
        "hook",
    ),
}
# Rules biff owns but never grants. A settings file can still hold them, and any
# one of them makes turning biff on or off prompt.
RETIRED_RULES: Final[dict[str, tuple[str, ...]]] = {
    "ask": _verb_rules("enable", "disable"),
}
_OWNED: Final[dict[str, tuple[str, ...]]] = {
    tier: (*rules, *RETIRED_RULES.get(tier, ())) for tier, rules in BIFF_RULES.items()
}
_RETIRED: Final = frozenset(r for rules in RETIRED_RULES.values() for r in rules)

_NEW_FILE_MODE: Final = 0o644
_NOFOLLOW: Final = os.O_NOFOLLOW | os.O_CLOEXEC


@final
class ProjectPermissions:
    """Add or remove biff's rules in one of a repo's ``.claude`` settings files.

    Every filesystem step runs relative to a ``.claude`` directory descriptor
    opened with ``O_NOFOLLOW``, so a symlinked ``.claude/``, ``settings.json``
    or lock file -- or one swapped in mid-run -- cannot redirect the write out
    of the repo. The read-modify-write holds the tool-agnostic
    ``.settings.json.punt-import.lock`` (other punt tools edit the same file;
    it is opened without truncation), inserts in sorted position without
    reordering existing entries, and does not write when nothing changes. Every
    other key and rule in the file is preserved.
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
        """Append each missing biff rule and remove the retired ones."""
        return self._update(BIFF_RULES, _RETIRED)

    def revoke(self) -> PermissionChange:
        """Remove every rule biff owns; return them."""
        gone = self._update({}, frozenset(r for rs in _OWNED.values() for r in rs))
        return replace(gone, changed=gone.retired, retired=())

    def retire(self, prepare: Callable[[], None]) -> PermissionChange:
        """Remove the retired rules, granting nothing.

        *prepare* runs only when the file holds a retired rule, before anything
        is written. Its ``ValueError`` or ``OSError`` is reported as a refusal.
        """

        def edit() -> PermissionChange:
            if not self._holds(_RETIRED):
                return PermissionChange()
            prepare()
            return self._update({}, _RETIRED)

        return self._reported(edit)

    def _holds(self, rules: Collection[str]) -> bool:
        """Return whether the settings file has any of *rules*."""
        with self._claude_dir(create=False) as dir_fd:
            if dir_fd is None or not self._exists(dir_fd, self._settings):
                return False
            settings = self._read(dir_fd, self._settings)[0]
            return any(
                rule in SettingsRules.rule_list(settings, tier, create=False)
                for tier in _OWNED
                for rule in rules
            )

    def undo(
        self, added: Collection[str], removed: Collection[str]
    ) -> PermissionChange:
        """Take *added* rules back out and put *removed* ones back."""
        restore = {
            tier: tuple(r for r in owned if r in removed)
            for tier, owned in _OWNED.items()
        }
        return self._update(restore, added)

    def _undo(self, added: tuple[str, ...], removed: tuple[str, ...]) -> None:
        """Run :meth:`undo` for the activation journal.

        Raises:
            ValueError: the settings file refuses the edit.
        """
        if error := self.undo(added, removed).error:
            raise ValueError(error)

    def _update(
        self, add: Mapping[str, tuple[str, ...]], drop: Collection[str]
    ) -> PermissionChange:
        """Remove *drop* and add *add* in one edit, reporting any refusal.

        The change lists what was added as ``changed`` and what was removed as
        ``retired``.
        """
        if self._root.resolve() == Path.home().resolve():
            return PermissionChange.refused(
                "the repo is the home directory, whose .claude/settings is user-global",
                self._settings,
            )
        creating = any(add.values())
        if not creating and not drop:
            return PermissionChange()

        def edit() -> PermissionChange:
            with self._claude_dir(create=creating) as dir_fd:
                if dir_fd is None:
                    return PermissionChange()
                added, removed = self._locked_apply(dir_fd, add, drop)
                return PermissionChange(
                    changed=added, retired=removed, settings=self._settings
                )

        return self._reported(edit)

    def _reported(self, edit: Callable[[], PermissionChange]) -> PermissionChange:
        """Run *edit*, reporting any refusal instead of raising it."""
        try:
            return edit()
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
        add: Mapping[str, tuple[str, ...]],
        drop: Collection[str],
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Run :func:`_apply` holding the shared lock in ``.claude``."""
        if not any(add.values()) and not self._exists(dir_fd, self._settings):
            return (), ()
        # Refuse a bad file before creating the lock, so a refusal leaves nothing
        # behind; the locked pass below re-validates.
        settings = self._read(dir_fd, self._settings)[0]
        for tier in _OWNED:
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
                added, removed = self._apply(dir_fd, add, drop)
                capture.on_edit(partial(self._undo, added, removed))
                return added, removed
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
        add: Mapping[str, tuple[str, ...]],
        drop: Collection[str],
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Edit each tier's list in place and write it back if it changed.

        Return the rules added and the rules removed.
        """
        settings, mode = self._read(dir_fd, self._settings)
        added: tuple[str, ...] = ()
        removed: tuple[str, ...] = ()
        for tier, owned in _OWNED.items():
            wanted = add.get(tier, ())
            have = SettingsRules.rule_list(settings, tier, create=bool(wanted))
            unwanted = tuple(r for r in owned if r in drop)
            removed += SettingsRules.edit(have, unwanted, add=False)
            added += SettingsRules.edit(have, wanted, add=True)
        if added or removed:
            self._write(dir_fd, json.dumps(settings, indent=2) + "\n", mode)
        return added, removed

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
