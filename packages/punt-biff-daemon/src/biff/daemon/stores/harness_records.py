"""The harness sessions biffd holds, kept on disk so a restart does not forget them."""

from __future__ import annotations

import logging
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Final, Self, final

from pydantic import BaseModel, ConfigDict, ValidationError

from biff.daemon.domain.refusal import RefusalError
from biff.daemon.domain.session_key import SessionKey
from biff.daemon.operations.harness_record_port import KeptSession
from biff.daemon.stores.activity_stamp import ActivityStamp
from biff.daemon.stores.durable_file import UnsyncedError, replace_durably
from biff.daemon.stores.unread_files import UnreadFiles
from biff.wire.frame_client import ClientType, Hello
from biff.wire.frame_reply import ErrorCode
from biff.wire.relay_seed import NO_RELAY_SETTINGS

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    from biff.wire.relay_seed import RelaySeed

__all__ = ["HarnessRecords", "KeptSession"]

logger = logging.getLogger(__name__)

_NO_MAC: Final = "0" * 64
"""A restored session has no connection, so no proof; the field only has a shape."""
_SUFFIX: Final = ".json"


class _StoredHello(BaseModel):
    """Who a kept session is: the hello's fields, without its proof."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    client: ClientType
    session_id: str
    main_agent_id: str
    cwd: str
    user: str


class _Stored(BaseModel):
    """What one record file holds; anything else in the file is refused."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    hello: _StoredHello
    dormant_since: datetime | None = None
    failed_starts: int = 0
    # biffd's seed identity when it opened the session: the variable names, the
    # relay's scheme and host, and one keyed hash of all the settings.  The file
    # holds no secret and no bare digest of one.
    relay_seed: str = NO_RELAY_SETTINGS.describe()


@final
class HarnessRecords:
    """One small file per harness session: who it is, where it runs, since when idle.

    Enough to build the session again at daemon start, dormant, so that
    retention, an end, and the mail waiting in its relay inbox still reach it.
    A shell session is not kept here: its record is the CLI session store's.
    """

    __slots__ = ("_root", "_seed")

    _root: Path
    _seed: str

    def __new__(cls, root: Path, seed: RelaySeed = NO_RELAY_SETTINGS) -> Self:
        """Keep the records under *root*, created when the first is kept.

        Each record is tagged with *seed*'s identity, the relay settings biffd
        holds as it opens the session.
        """
        self = super().__new__(cls)
        self._root = root
        self._seed = seed.identity()
        return self

    def keep(self, hello: Hello) -> None:
        """Keep the new session *hello* opened, with a connection on it.

        Raises:
            RefusalError: The record cannot be written; the session is then not
                opened, since a restart would forget it.
        """
        stored = _Stored(
            hello=_StoredHello(
                client=hello.client,
                session_id=hello.session_id,
                main_agent_id=hello.main_agent_id,
                cwd=hello.cwd,
                user=hello.user,
            ),
            relay_seed=self._seed,
        )
        try:
            self._write(self._root, hello.session_id, stored)
        except OSError as exc:
            msg = f"cannot keep the session record in {self._root}: {exc}"
            raise RefusalError.of(ErrorCode.INTERNAL, msg) from exc

    @contextmanager
    def kept_while_opening(self, hello: Hello, *, keep: bool) -> Generator[None]:
        """Keep *hello*'s record (when *keep*) while its session opens.

        The record is written before the relay can list the session, and removed
        again if the opening raises.  A daemon killed while the session is still
        opening leaves the record, so a restart may restore a session that never
        attached.

        Raises:
            RefusalError: The record cannot be written (see :meth:`keep`).
        """
        if keep:
            self.keep(hello)
        try:
            yield
        except BaseException:
            if keep:
                logger.info(
                    "session %s did not open; dropping its record in %s",
                    hello.session_id,
                    self._root,
                )
                self.remove(SessionKey.of(hello))
            raise

    def mark(self, key: SessionKey, dormant_since: datetime | None) -> None:
        """Record when the session's last connection left (``None``: one is on it)."""
        self._change(
            self._root,
            key,
            lambda s: s.model_copy(
                update={"dormant_since": dormant_since, "failed_starts": 0}
            ),
        )

    def attached(self, key: SessionKey, run: str) -> None:
        """Record that a connection is on the session, and the run it claims.

        An empty *run* is a client that claims none, and leaves the kept run be.
        """

        def step(stored: _Stored) -> _Stored:
            hello = stored.hello
            if run:
                hello = hello.model_copy(update={"main_agent_id": run})
            return stored.model_copy(
                update={"hello": hello, "dormant_since": None, "failed_starts": 0}
            )

        self._change(self._root, key, step)

    def failed(self, key: SessionKey) -> int:
        """Count one more start that could not build the session; return the count."""
        stored = self._change(
            self._root,
            key,
            lambda s: s.model_copy(update={"failed_starts": s.failed_starts + 1}),
        )
        return 1 if stored is None else stored.failed_starts

    def remove(self, key: SessionKey) -> None:
        """Forget the session *key* names; a session that was never kept is fine.

        A record that cannot be deleted is logged and left: the end that called
        this has already happened, and a restart would restore the session until
        retention ends it again.
        """
        path = self._path(self._root, key.session_id)
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logger.exception(
                "could not delete the record of session %s at %s", key.session_id, path
            )

    @staticmethod
    def activity_stamp(session_id: str) -> ActivityStamp:
        """Return the stamp the hook of session *session_id* keeps."""
        return ActivityStamp(session_id)

    @staticmethod
    def remove_status_files(session_id: str) -> None:
        """Remove the files the session's hook left; one that cannot go is logged."""
        UnreadFiles(session_id).remove()

    def load(self) -> tuple[KeptSession, ...]:
        """Return every kept session; an unreadable record is skipped and logged.

        Raises:
            OSError: The directory that holds the records cannot be listed.
        """
        if not self._root.is_dir():
            return ()
        kept: list[KeptSession] = []
        # iterdir raises on an unreadable directory; glob would list nothing.
        for path in sorted(p for p in self._root.iterdir() if p.name.endswith(_SUFFIX)):
            try:
                kept.append(self._parse(path))
            except (OSError, ValueError, ValidationError):
                logger.warning(
                    "skipping unreadable session record %s", path, exc_info=True
                )
        return tuple(kept)

    @classmethod
    def _change(
        cls, root: Path, key: SessionKey, step: Callable[[_Stored], _Stored]
    ) -> _Stored | None:
        """Rewrite one record with *step* applied; ``None``: it could not be.

        A failure is logged, never raised: the record is a promise for a restart,
        and the session in memory is fine without it.
        """
        path = cls._path(root, key.session_id)
        try:
            changed = step(cls._read(path))
            cls._write(root, key.session_id, changed)
        except FileNotFoundError:
            # The session ended and its record went with it; a connection that
            # leaves afterwards has nothing to mark.
            logger.debug("no record at %s to update", path)
            return None
        except (OSError, ValueError, ValidationError):
            logger.warning("could not update the record at %s", path, exc_info=True)
            return None
        return changed

    @staticmethod
    def _parse(path: Path) -> KeptSession:
        stored = HarnessRecords._read(path)
        hello = Hello(mac=_NO_MAC, **stored.hello.model_dump())
        since = stored.dormant_since
        return KeptSession(
            hello=hello,
            dormant_since=None if since is None else since.astimezone(UTC),
            failed_starts=stored.failed_starts,
            relay_seed=stored.relay_seed,
        )

    @staticmethod
    def _read(path: Path) -> _Stored:
        return _Stored.model_validate_json(path.read_text())

    @staticmethod
    def _write(root: Path, session_id: str, stored: _Stored) -> None:
        """Replace the session's record with *stored*, durably."""
        name = f"{session_id}{_SUFFIX}"
        try:
            replace_durably(root, name, stored.model_dump_json(indent=2))
        except UnsyncedError:
            logger.warning("record %s written; its directory entry is not synced", name)

    @staticmethod
    def _path(root: Path, session_id: str) -> Path:
        # A session id has passed the id charset (``Hello``), so it cannot climb out.
        return root / f"{session_id}{_SUFFIX}"
