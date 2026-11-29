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
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, Self, cast, final

from biff._enablement_rollback import capture_locked_write

if TYPE_CHECKING:
    from collections.abc import Iterable

__all__ = ["BIFF_RULES", "PermissionChange", "ProjectPermissions"]

# Broad allow per surface with exact ask carve-outs (permissions.md §6): ask
# beats allow, so the machine- and repo-mutating verbs keep prompting while new
# safe commands, MCP tools and skills work without a rule update.
# Each mutating verb gets two rules, ``biff V`` and ``biff V:*``, covering the
# bare verb and the verb with arguments. There is deliberately no rule for a
# global option before the verb: a mid-pattern ``*`` matches any text, so no
# glob can tell ``biff --quiet uninstall`` from ``biff --quiet wall enable``,
# whose message merely names a verb. Read-only ``biff --version`` and
# ``biff --help`` therefore fall through to the allow rule. Enable adds every
# missing member; disable removes these exact values. Only ``_LEGACY_RULES``
# names the dropped rules that both enable and disable still strip.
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
# Strip rules biff no longer owns during both enable and disable: ``Bash(biff -*)``
# was overbroad (it matched ``biff --version``); ``biff serve`` no longer exists.
_SERVE: Final = ("Bash(biff serve)", "Bash(biff serve:*)")
_LEGACY_RULES: Final[dict[str, tuple[str, ...]]] = {"ask": ("Bash(biff -*)", *_SERVE)}

_NEW_FILE_MODE: Final = 0o644
_SETTINGS: Final = "settings.json"
_NOFOLLOW: Final = os.O_NOFOLLOW | os.O_CLOEXEC


@dataclass(frozen=True, slots=True)
class PermissionChange:
    """What a grant or revoke did to the project's ``.claude/settings.json``.

    ``changed`` lists the rules added (grant) or removed (revoke);
    ``stripped`` lists the legacy rules a grant dropped. An empty ``changed``
    and ``stripped`` with no ``error`` means the file already matched. ``error``
    explains why the file was left untouched, and ``fix`` says what the operator
    does about it.
    """

    changed: tuple[str, ...] = ()
    stripped: tuple[str, ...] = ()
    error: str = ""
    fix: str = ""
    settings: str = _SETTINGS

    def lines(self, verb: str) -> list[str]:
        """Return one report line per changed rule, the refusal, or none."""
        if self.error:
            return [f"Permissions not changed: {self.error}"]
        return [
            *(f"Permission {verb} .claude/{self.settings}: {r}" for r in self.changed),
            *(
                f"Permission removed from .claude/{self.settings}: {r}"
                for r in self.stripped
            ),
        ]

    @classmethod
    def refused(cls, error: str, settings: str = _SETTINGS) -> PermissionChange:
        """Return the change for a file left untouched because of *error*."""
        return cls(error=error, fix=f"Fix .claude/{settings}", settings=settings)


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
        self._settings = "settings.local.json" if local else _SETTINGS
        return self

    def grant(self) -> PermissionChange:
        """Append each missing biff rule and drop legacy ones; return the added."""
        return self._update(self._root, BIFF_RULES, add=True, strip=_LEGACY_RULES)

    def revoke(self, rules: Iterable[str] | None = None) -> PermissionChange:
        """Remove *rules* (default: every biff and legacy rule); return them."""
        if rules is None:
            return self._update(
                self._root,
                {
                    tier: (*owned, *_LEGACY_RULES.get(tier, ()))
                    for tier, owned in BIFF_RULES.items()
                },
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
        strip: dict[str, tuple[str, ...]] | None = None,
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
            root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
            try:
                dir_fd = ProjectPermissions._open_claude_dir(root_fd, create=add)
                if dir_fd is None:
                    return PermissionChange()
                try:
                    changed, stripped = self._locked_apply(
                        dir_fd, rules, add=add, strip=strip or {}
                    )
                    return PermissionChange(
                        changed=changed, stripped=stripped, settings=self._settings
                    )
                finally:
                    os.close(dir_fd)
            finally:
                os.close(root_fd)
        except ValueError as exc:
            return PermissionChange.refused(
                str(exc).replace(_SETTINGS, self._settings), self._settings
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
        strip: dict[str, tuple[str, ...]],
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Run :func:`_apply` holding the shared lock in ``.claude``."""
        if not add and not self._exists(dir_fd, self._settings):
            return (), ()
        # Refuse a bad file before creating the lock, so a refusal leaves nothing
        # behind; the locked pass below re-validates.
        settings = self._read(dir_fd, self._settings)[0]
        for tier in (*rules, *strip):
            ProjectPermissions._rule_list(settings, tier, create=False)
        lock_name = f".{self._settings}.punt-import.lock"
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
            with capture_locked_write(self._root / ".claude" / self._settings):
                return self._apply(dir_fd, rules, add=add, strip=strip)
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
        strip: dict[str, tuple[str, ...]],
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Edit each tier's list in place and write it back if it changed.

        Return the rules added or removed as asked, and the *strip* rules a
        grant dropped, which are kept apart so a rollback revokes only the first.
        """
        settings, mode = self._read(dir_fd, self._settings)
        stripped = ProjectPermissions._strip(settings, strip)
        changed: tuple[str, ...] = ()
        for tier, owned in rules.items():
            have = ProjectPermissions._rule_list(settings, tier, create=add)
            changed += ProjectPermissions._edit(have, owned, add=add)
        if changed or stripped:
            self._write(dir_fd, json.dumps(settings, indent=2) + "\n", mode)
        return changed, stripped

    @staticmethod
    def _strip(
        settings: dict[str, object], strip: dict[str, tuple[str, ...]]
    ) -> tuple[str, ...]:
        """Drop each tier's legacy rules; return the ones that were present."""
        dropped: tuple[str, ...] = ()
        for tier, legacy in strip.items():
            have = ProjectPermissions._rule_list(settings, tier, create=False)
            dropped += tuple(rule for rule in have if rule in legacy)
            have[:] = [rule for rule in have if rule not in legacy]
        return dropped

    @staticmethod
    def _edit(
        have: list[object], owned: tuple[str, ...], *, add: bool
    ) -> tuple[str, ...]:
        """Add the missing *owned* rules to *have*, or remove the present ones."""
        if add:
            added = tuple(rule for rule in owned if rule not in have)
            for rule in sorted(added):
                position = next(
                    (
                        i
                        for i, item in enumerate(have)
                        if isinstance(item, str) and item > rule
                    ),
                    len(have),
                )
                have.insert(position, rule)
            return added
        removed = tuple(rule for rule in owned if rule in have)
        have[:] = [rule for rule in have if rule not in removed]
        return removed

    @staticmethod
    def _read(dir_fd: int, name: str = _SETTINGS) -> tuple[dict[str, object], int]:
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
        return ProjectPermissions._parse(raw), stat.S_IMODE(info.st_mode)

    @staticmethod
    def _parse(raw: bytes) -> dict[str, object]:
        """Decode a settings file; refuse bad UTF-8, bad JSON and a non-object."""
        try:
            data: object = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError as exc:
            msg = f".claude/settings.json is not valid JSON ({exc.msg})"
            raise ValueError(msg) from exc
        except UnicodeDecodeError as exc:
            msg = ".claude/settings.json is not valid UTF-8"
            raise ValueError(msg) from exc
        if not isinstance(data, dict):
            msg = ".claude/settings.json is not a JSON object"
            raise ValueError(msg)
        return cast("dict[str, object]", data)

    @staticmethod
    def _rule_list(
        settings: dict[str, object], tier: str, *, create: bool = True
    ) -> list[object]:
        """Return ``permissions.<tier>``, created if absent and *create*.

        A ``permissions`` or tier list of the wrong type is the user's data, so it
        is reported rather than overwritten. Containers created here are only
        written when a rule changes.
        """
        permissions = settings.setdefault("permissions", {})
        if not isinstance(permissions, dict):
            msg = ".claude/settings.json 'permissions' is not an object"
            raise ValueError(msg)
        tiers = cast("dict[str, object]", permissions)
        rules = tiers.setdefault(tier, []) if create else tiers.get(tier, [])
        if not isinstance(rules, list):
            msg = f".claude/settings.json 'permissions.{tier}' is not a list"
            raise ValueError(msg)
        return cast("list[object]", rules)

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
