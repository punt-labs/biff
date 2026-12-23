"""Write-ahead recovery for the files owned by machine installation."""

from __future__ import annotations

import fcntl
import os
import stat
from collections.abc import Generator, Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field

from biff.cli.proxy_install import ProxyInstaller
from biff.wire import _stdlib

_PROFILE = Path("mcp-proxy/biff.toml")
_BACKUP = _PROFILE.with_suffix(".previous")
_DEVIN = Path("mcp-proxy/devin.toml")
_PREFERENCES = Path("biff/excluded-plugins")
_JOURNAL = Path("biff/install-recovery.json")
_HEADER = b"# Managed by biff proxy-profile\n"


class _Record(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        ser_json_bytes="base64",
        val_json_bytes="base64",
    )


class _File(_Record):
    content: bytes
    mode: int = Field(default=0o600, ge=0, le=0o777)

    @classmethod
    def read(cls, path: Path) -> Self | None:
        try:
            ProxyInstaller.verify_directory(path.parent.parent)
            ProxyInstaller.verify_directory(path.parent)
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return None
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if not cls.owned(info):
                msg = f"unsafe install file: {path}"
                raise OSError(msg)
            return cls(content=stream.read(), mode=stat.S_IMODE(info.st_mode))

    @staticmethod
    def owned(info: os.stat_result) -> bool:
        return all(
            (stat.S_ISREG(info.st_mode), info.st_uid == os.getuid(), info.st_nlink == 1)
        )

    @staticmethod
    def sync(directory: Path) -> None:
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    @classmethod
    def require(cls, path: Path, expected: _File | None) -> None:
        if cls.read(path) != expected:
            msg = f"changed file: {path}"
            raise OSError(msg)

    def publish(self, path: Path, prior: _File | None) -> None:
        self.require(path, prior)
        if self == prior:
            return
        with NamedTemporaryFile(dir=path.parent, delete_on_close=False) as staged:
            staged.write(self.content)
            staged.flush()
            os.fchmod(staged.fileno(), self.mode)
            os.fsync(staged.fileno())
            self.require(path, prior)
            Path(staged.name).replace(path)
        self.sync(path.parent)

    def remove(self, path: Path, *, journal: bool = False) -> None:
        self.require(path, self)
        path.unlink()
        try:
            self.sync(path.parent)
        except OSError:
            # The unlink is visible even though it may not survive a crash.
            # Rollback needs the journal to check for edits and restore files.
            if journal:
                self.publish(path, None)
            raise


class _DevinStage(_Record):
    name: str = Field(pattern=r"^tmp[a-z0-9_]{8}$")
    device: int
    inode: int

    def matches(self, info: os.stat_result) -> bool:
        return (info.st_dev, info.st_ino) == (self.device, self.inode)

    @staticmethod
    def _validate_link(info: os.stat_result, profile: Path) -> None:
        if info.st_nlink == 2 and not os.path.samestat(info, profile.lstat()):
            raise OSError("unexpected Devin profile link")
        if not stat.S_ISREG(info.st_mode) or info.st_nlink > 2:
            raise OSError("unsafe Devin staging file")

    def cleanup(self, profile: Path) -> None:
        """Remove only the staged name left by a crash during exclusive linking."""
        ProxyInstaller.verify_directory(profile.parent.parent)
        ProxyInstaller.verify_directory(profile.parent)
        staged = profile.with_name(self.name)
        try:
            info = staged.lstat()
        except FileNotFoundError:
            return
        if (info.st_uid, info.st_dev, info.st_ino) != (
            os.getuid(),
            self.device,
            self.inode,
        ):
            raise OSError("Devin staging file changed")
        self._validate_link(info, profile)
        ProxyInstaller.verify_devin_stage(staged, info)
        staged.unlink()
        _File.sync(profile.parent)


class _Change(_Record):
    prior: _File | None
    expected: _File | None

    @classmethod
    def capture(cls, path: Path, content: bytes | None) -> Self | None:
        if content is None:
            return None
        return cls(prior=_File.read(path), expected=_File(content=content))

    def backup(self, path: Path) -> Self:
        prior = _File.read(path)
        source = prior
        if self.prior and self.expected and self.prior.content != self.expected.content:
            source = self.prior
        expected = _File(content=source.content) if source else None
        return type(self)(prior=prior, expected=expected)

    def check(self, path: Path) -> None:
        if _File.read(path) not in (self.prior, self.expected):
            msg = f"changed file: {path}"
            raise OSError(msg)

    def apply(self, path: Path) -> None:
        if self.expected is not None:
            self.expected.publish(path, self.prior)
        else:
            _File.require(path, None)

    def validate_profile(self) -> None:
        for state in (self.prior, self.expected):
            if state and not state.content.startswith(_HEADER):
                msg = "refusing to change unmanaged proxy profile"
                raise ValueError(msg)

    def validate_devin(self) -> None:
        template = Path(__file__).with_name("devin.toml").read_bytes()
        if self.expected != _File(content=template):
            raise ValueError
        if self.prior and self.prior.content != template:
            raise ValueError

    def create_devin(self, path: Path, record: InstallRecovery) -> InstallRecovery:
        """Link the staged profile without replacing a concurrent creator."""
        if self.expected is None or self.prior is not None:
            raise ValueError
        _File.require(path, None)
        with NamedTemporaryFile(dir=path.parent, prefix="tmp") as staged:
            staged.write(self.expected.content)
            staged.flush()
            os.fchmod(staged.fileno(), self.expected.mode)
            os.fsync(staged.fileno())
            info = os.fstat(staged.fileno())
            identity = _DevinStage(
                name=Path(staged.name).name, device=info.st_dev, inode=info.st_ino
            )
            published = record.claim_devin(identity)
            os.link(staged.name, path, follow_symlinks=False)
        _File.sync(path.parent)
        return published

    def restore(self, path: Path) -> None:
        if _File.read(path) == self.prior:
            return
        if self.prior is not None:
            self.prior.publish(path, self.expected)
        elif self.expected is not None:
            self.expected.remove(path)


class InstallRecovery(_Record):
    """Keep both sides of every write until the entire install succeeds."""

    version: Literal[1]
    profile: _Change | None
    backup: _Change | None
    preferences: _Change | None
    devin: _Change | None = None
    devin_identity: _DevinStage | None = None

    @classmethod
    def check_devin(cls, *, required: bool) -> bytes:
        """Accept only the exact profile the standalone plugin will use."""
        template = Path(__file__).with_name("devin.toml").read_bytes()
        current = _File.read(cls._path(_DEVIN))
        if current is not None and current.content != template:
            msg = (
                "unexpected devin.toml; preserve it and check the Devin plugin version"
            )
            raise ValueError(msg)
        if required and (not current or current.mode != 0o600):
            msg = "missing or unsafe devin.toml; run biff install --plugins devin"
            raise ValueError(msg)
        return template

    @staticmethod
    def _path(relative: Path) -> Path:
        return Path.home() / ".punt-labs" / relative

    @staticmethod
    def owned_file(path: Path, kind: str) -> os.stat_result | None:
        """Accept absent paths or regular files owned solely by this user."""
        try:
            info = path.lstat()
        except FileNotFoundError:
            return None
        if not _File.owned(info):
            msg = f"unsafe {kind}: {path}"
            raise OSError(msg)
        return info

    @staticmethod
    def _directory(path: Path) -> None:
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
            msg = f"unsafe or symlinked installation directory: {path}"
            raise OSError(msg)

    @classmethod
    def _pending(cls, path: Path) -> bool:
        try:
            cls._directory(path.parent.parent)
            cls._directory(path.parent)
            path.lstat()
        except FileNotFoundError:
            return False
        return True

    @staticmethod
    def provision() -> None:
        """Create and validate the journal directory before service registration."""
        root = Path.home() / ".punt-labs"
        root.mkdir(mode=0o700, exist_ok=True)
        InstallRecovery._directory(root)
        _stdlib.provision_home()
        ProxyInstaller.verify_directory(root / "biff")

    @staticmethod
    @contextmanager
    def locked() -> Generator[None]:
        """Serialize writers without creating files before preflight."""
        Path.home().mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(Path.home(), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                msg = "Wait for another Biff installation to finish, then retry."
                raise RuntimeError(msg) from exc
            yield
        finally:
            os.close(fd)

    @classmethod
    def install(
        cls, preferences: bytes | None, undo: ExitStack, bridges: tuple[str, ...]
    ) -> InstallRecovery:
        """Keep the journal until all selected hosts pass verification."""
        candidate = (
            Path(__file__).with_name("biff.toml").read_bytes()
            if set(bridges) - {"devin"}
            else None
        )
        record = cls.prepare(candidate, preferences, devin="devin" in bridges)
        undo.callback(record.recover)
        return record._install_profiles() if bridges else record

    def _install_profiles(self) -> InstallRecovery:
        try:
            ProxyInstaller.require_proxy()
            published = self.publish_profile()
            if self.profile:
                ProxyInstaller.validate("biff")
            if self.devin:
                ProxyInstaller.validate("devin")
            published.publish_backup()
            return published
        except ValueError as exc:
            raise RuntimeError(str(exc)) from exc

    @classmethod
    def prepare(
        cls, candidate: bytes | None, preferences: bytes | None, *, devin: bool = False
    ) -> Self:
        """Persist all prior and intended states before publishing any file."""
        saved = _Change.capture(cls._path(_PREFERENCES), preferences)
        profile = _Change.capture(cls._path(_PROFILE), candidate)
        backup = profile.backup(cls._path(_BACKUP)) if profile else None
        template = cls.check_devin(required=False) if devin else None
        extra = _Change.capture(cls._path(_DEVIN), template)
        record = cls(
            version=1, profile=profile, backup=backup, preferences=saved, devin=extra
        )
        record._validate()
        if record._changed():
            path = cls._path(_JOURNAL)
            ProxyInstaller.verify_directory(path.parent.parent)
            ProxyInstaller.verify_directory(path.parent)
            record._encoded().publish(path, None)
            _File.sync(path.parent.parent)
            _File.sync(Path.home())
        return record

    def _validate(self) -> None:
        if self.devin:
            self.devin.validate_devin()
        if (self.profile is None) != (self.backup is None):
            raise ValueError
        for change in (self.profile, self.backup):
            if change is not None:
                change.validate_profile()

    def _entries(self) -> Iterator[tuple[Path, _Change]]:
        for name, change in (
            (_PROFILE, self.profile),
            (_BACKUP, self.backup),
            (_DEVIN, self.devin),
            (_PREFERENCES, self.preferences),
        ):
            if change is not None:
                yield self._path(name), change

    def _changed(self) -> bool:
        changes = (self.profile, self.backup, self.devin, self.preferences)
        return any(c.prior != c.expected for c in changes if c is not None)

    def _encoded(self) -> _File:
        # Journals made before Devin support must still compare byte-for-byte.
        omit: set[str] = {"devin"} if self.devin is None else set()
        if self.devin_identity is None:
            omit.add("devin_identity")
        return _File(content=self.model_dump_json(exclude=omit).encode())

    def _require_journal(self) -> None:
        if self._changed():
            _File.require(self._path(_JOURNAL), self._encoded())

    def publish_profile(self) -> InstallRecovery:
        """Return the journal governing the published profiles."""
        self._require_journal()
        if self.profile:
            self.profile.apply(self._path(_PROFILE))
        if self.devin:
            if self.devin.prior is None:
                return self.devin.create_devin(self._path(_DEVIN), self)
            self.devin.apply(self._path(_DEVIN))
        return self

    def claim_devin(self, identity: _DevinStage) -> Self:
        """Record the staged inode before making the profile visible."""
        record = self.model_copy(update={"devin_identity": identity})
        record._encoded().publish(self._path(_JOURNAL), self._encoded())
        return record

    def publish_backup(self) -> None:
        """Rotate the backup only after the proxy accepts the new profile."""
        self._require_journal()
        if self.profile:
            _File.require(self._path(_PROFILE), self.profile.expected)
        if self.backup:
            self.backup.apply(self._path(_BACKUP))

    def commit(self) -> None:
        """Publish exclusions and discard evidence only for verified files."""
        self._require_journal()
        for path, change in self._entries():
            if path != self._path(_PREFERENCES):
                _File.require(path, change.expected)
        if self.preferences:
            self.preferences.apply(self._path(_PREFERENCES))
        for path, change in self._entries():
            _File.require(path, change.expected)
        if self._changed():
            self._finish_journal()

    def _finish_journal(self) -> None:
        path = self._path(_JOURNAL)
        try:
            self._encoded().remove(path, journal=True)
        except OSError:
            # Directory sync and republishing can both fail. The in-memory
            # record still has the checked prior state for this transaction.
            if not self._pending(path):
                self._restore()
            raise

    @classmethod
    def recover(cls) -> bool:
        """Restore an interrupted installation without calling external tools."""
        path = cls._path(_JOURNAL)
        try:
            if not cls._pending(path):
                return False
            file = _File.read(path)
            if file is None:
                msg = "recovery journal disappeared"
                raise OSError(msg)
            cls._decode(file)._restore()
            file.remove(path, journal=True)
        except (OSError, ValueError) as exc:
            msg = (
                f"Recovery conflict ({exc}). Back up {cls._path(_PROFILE)}, "
                "biff.previous, devin.toml and excluded-plugins separately. "
                f"Inspect {path} "
                "(URL-safe base64 content, decimal mode). Restore the conflicting "
                "file to its prior or expected bytes and mode, or move it aside "
                "if prior is null. Run biff install --recover, then reapply edits."
            )
            raise RuntimeError(msg) from exc
        return True

    @classmethod
    def _decode(cls, file: _File) -> Self:
        try:
            record = cls.model_validate_json(file.content)
            record._validate()
            if file != record._encoded():
                raise ValueError
        except ValueError as exc:
            msg = "invalid or unsafe recovery journal"
            raise ValueError(msg) from exc
        return record

    def _restore(self) -> None:
        if self.devin_identity:
            self.devin_identity.cleanup(self._path(_DEVIN))
        for path, change in self._entries():
            change.check(path)
        for path, change in self._restorable():
            change.restore(path)
        for path, change in self._restorable():
            _File.require(path, change.prior)

    def _restorable(self) -> Iterator[tuple[Path, _Change]]:
        for path, change in self._entries():
            if all((change is self.devin, change.prior is None)) and path.exists():
                info = path.lstat()
                if not self.devin_identity or not self.devin_identity.matches(info):
                    continue
            yield path, change
