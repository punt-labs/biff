"""The files the spill lives in: read without trust, written without loss."""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, cast, final

from pydantic import ValidationError

from biff.daemon.operations.spill_entry import Spilled, SpillKey
from biff.daemon.stores.durable_file import UnsyncedError, replace_durably

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

__all__ = ["SpillFile"]

logger = logging.getLogger(__name__)

_SHELF_SUFFIX = ".undeliverable"


@dataclass(frozen=True, slots=True)
class _Snapshot:
    seq: int = -1
    items: Sequence[object] = ()
    identity: str | None = None
    supersedes: str | None = None

    def supersedes_file(self, other: _Snapshot) -> bool:
        return self.supersedes is not None and self.supersedes == other.identity


@final
@dataclass(frozen=True, slots=True)
class _RawEntry:
    """One stored entry as found on disk, before it is known to be well formed."""

    item: object

    def describe(self) -> str:
        """Return a session id and message ids, as far as the entry has them."""
        item = self.item
        if not isinstance(item, dict):
            return repr(item)[:200]
        entry = cast("dict[str, object]", item)
        ids: list[str] = []
        held = entry.get("held")
        for one in cast("list[object]", held) if isinstance(held, list) else ():
            if not isinstance(one, dict):
                continue
            message = cast("dict[str, object]", one).get("message")
            if isinstance(message, dict):
                ids.append(str(cast("dict[str, object]", message).get("id")))
        return f"session {entry.get('session_id')!r} messages {ids}"

    def message_count(self) -> int:
        """Return how many messages the entry claims to hold, if it says."""
        item = self.item
        if not isinstance(item, dict):
            return 0
        held = cast("dict[str, object]", item).get("held", [])
        return len(cast("list[object]", held)) if isinstance(held, list) else 0


@final
class SpillFile:
    """The spill file, a second place to write it, and the shelf beside it.

    This file is the only copy of mail the relay already gave up, so reading it
    never raises, a file or an entry it cannot read is set aside under a name that
    is never reused, and a write that fails is tried at the second place.  Every
    write is a whole snapshot. A replacement for an unreadable file identifies
    that exact file; otherwise the highest sequence wins.
    """

    __slots__ = ("_carried", "_carried_to", "_fallback", "_path", "_seq", "_unread")

    _path: Path
    _fallback: Path
    _seq: int
    _unread: dict[Path, tuple[str | None, int]]
    """Files that exist but could not be read for an I/O reason; never moved or
    replaced, since the mail in them is still there."""
    _carried: list[object]
    """Entries that could not be set aside; every snapshot carries them until then."""
    _carried_to: Path | None

    def __new__(cls, path: Path, fallback: Path) -> Self:
        """Keep the spill in *path*, and in *fallback* when *path* cannot be written."""
        self = super().__new__(cls)
        self._path = path
        self._fallback = fallback
        self._seq = 0
        self._unread = {}
        self._carried = []
        self._carried_to = None
        return self

    def read(self) -> dict[SpillKey, Spilled]:
        """Return the newest snapshot; what cannot be parsed is set aside.

        A file that cannot be read for an I/O reason stays where it is, and the
        log says what that costs.
        """
        before = len(self.asides("unreadable"))
        self._unread = {}
        primary = self._read_snapshot(self._path)
        fallback = self._read_snapshot(self._fallback)
        snapshot, items = self._resolve_snapshots(primary, fallback)
        self._seq = max(primary.seq, fallback.seq, 0)
        if self._unread:
            floor = max(mtime for _, mtime in self._unread.values())
            self._seq = max(self._seq, time.time_ns(), floor + 1)
            self._say_unread(snapshot.seq, items)
        if len(self.asides("unreadable")) > before and items:
            logger.critical(
                "a spill file could not be parsed and was set aside; the older "
                "snapshot is used, and it may replay mail already filed back"
            )
        return {item.key: item for item in items}

    def _resolve_snapshots(
        self, primary: _Snapshot, fallback: _Snapshot
    ) -> tuple[_Snapshot, list[Spilled]]:
        # Do not rewrite a superseded file during repair: doing so would change
        # its identity before the next snapshot can be committed.
        if primary.supersedes_file(fallback):
            self._entries(self._fallback, fallback, repair=True, rewrite=False)
            return primary, self._entries(self._path, primary, repair=True)
        if fallback.supersedes_file(primary):
            self._entries(self._path, primary, repair=True, rewrite=False)
            return fallback, self._entries(self._fallback, fallback, repair=True)
        saved = self._entries(self._path, primary, repair=True)
        alternate = self._entries(self._fallback, fallback, repair=True)
        return (
            (primary, saved) if primary.seq >= fallback.seq else (fallback, alternate)
        )

    @staticmethod
    def _fingerprint(path: Path) -> tuple[str | None, int]:
        try:
            info = path.stat()
        except OSError:
            return None, 0
        mtime = info.st_mtime_ns
        return f"{info.st_dev}:{info.st_ino}:{info.st_size}:{mtime}", mtime

    def _say_unread(self, seq: int, items: Sequence[Spilled]) -> None:
        """Say what an I/O failure reading a snapshot means for the mail."""
        names = ", ".join(str(p) for p in sorted(self._unread))
        if seq < 0:
            logger.critical(
                "the only snapshot of the spill, %s, cannot be read (I/O error); "
                "the mail in it is not in the live spill, and the file is kept",
                names,
            )
            return
        logger.critical(
            "%s cannot be read (I/O error), so mail that only it holds is not in "
            "the live spill; the older snapshot (%d messages) is used and may "
            "replay mail already filed back; the file is kept",
            names,
            sum(len(item.held) for item in items),
        )

    def asides(self, *kinds: str) -> list[Path]:
        """Return the files set aside as *kinds* (every kind if none), both places."""
        found: list[Path] = []
        for path in {self._path, self._fallback}:
            for kind in kinds or ("corrupt", "unreadable"):
                pattern = f"{path.stem}.{kind}-*{path.suffix}"
                found.extend(path.parent.glob(pattern))
        return sorted(found)

    def take_shelf(self) -> list[Spilled]:
        """Return what the shelf holds, for another try; the shelf is left as is."""
        return self._read_one(self._path.with_suffix(_SHELF_SUFFIX))

    def set_shelf(self, items: Sequence[Spilled]) -> bool:
        """Make *items* the whole shelf, none removing it; say whether it was done."""
        if not items:
            self.clear_shelf()
            return True
        try:
            self._replace(self._path.with_suffix(_SHELF_SUFFIX), list(items), 0)
        except OSError:
            logger.exception("could not rewrite the shelf")
            return False
        return True

    def clear_shelf(self) -> None:
        """Remove the shelf, whose mail is in the spill again."""
        self._drop(self._path.with_suffix(_SHELF_SUFFIX))

    def write(self, entries: Mapping[SpillKey, Spilled]) -> None:
        """Make the spill hold *entries*, as the newest snapshot.

        Raises:
            OSError: Neither place could be written.
        """
        kept = [item for item in entries.values() if item.held]
        seq = self._seq + 1
        self._settle_carried()
        written = self._write_first(kept, seq)
        other = self._fallback if written == self._path else self._path
        self._seq = seq
        # The older snapshot; read ignores it if this fails.  An empty snapshot is
        # the newest, so it stays until the older file is really gone.
        gone = other not in self._unread and self._drop(other)
        if not kept and gone:
            self._drop(written)

    def _write_first(self, kept: Sequence[Spilled], seq: int) -> Path:
        """Write the snapshot to the first place that takes it; return that place.

        A place whose file could not be read is not replaced: the mail in it is
        still there.
        """
        places = [p for p in (self._path, self._fallback) if p not in self._unread]
        error = OSError("every spill file is unreadable and none is replaced")
        for place in places:
            other = self._fallback if place == self._path else self._path
            try:
                self._replace(
                    place,
                    kept,
                    seq,
                    self._carried,
                    supersedes=self._unread.get(other, (None, 0))[0],
                )
            except OSError as exc:
                error = exc
                logger.critical("could not write the spill to %s", place)
            else:
                return place
        raise error

    def shelve(self, item: Spilled) -> bool:
        """Keep *item* for good on the shelf beside the spill; say whether it was.

        An entry of the same session and relay is merged into; one of another relay
        (or that never replays) stays beside it, so the shelf may hold several
        entries for one session.
        """
        shelf = self._path.with_suffix(_SHELF_SUFFIX)
        held = self._read_one(shelf)
        for i, earlier in enumerate(held):
            if earlier.key == item.key and earlier.can_merge(item):
                held[i] = earlier.merged_with(item)
                break
        else:
            if not any(self._same_mail(e, item) for e in held):
                held.append(item)
        try:
            self._replace(shelf, held, 0)
        except OSError:
            logger.exception("could not shelve the mail of session %s", item.session_id)
            return False
        return True

    @staticmethod
    def _same_mail(one: Spilled, other: Spilled) -> bool:
        """Return whether two entries are one session's, relay's and mail."""
        ids = {h.message.id for h in one.held}
        return (
            one.key == other.key
            and one.relay == other.relay
            and ids == {h.message.id for h in other.held}
        )

    def shelved(self) -> int:
        """Return how many messages are on the shelf; a read that moves nothing."""
        held = self._read_one(self._path.with_suffix(_SHELF_SUFFIX), repair=False)
        return sum(len(item.held) for item in held)

    @staticmethod
    def _replace(
        path: Path,
        items: Sequence[Spilled],
        seq: int,
        opaque: Sequence[object] = (),
        *,
        supersedes: str | None = None,
    ) -> None:
        """Write *items*, then *opaque* raw entries, to *path*.

        A file whose directory entry is unsynced counts as written.
        """
        spilled = [*(i.model_dump(mode="json") for i in items), *opaque]
        snapshot: dict[str, object] = {"seq": seq, "spilled": spilled}
        if supersedes is not None:
            snapshot["supersedes"] = supersedes
        text = json.dumps(snapshot)
        try:
            replace_durably(path.parent, path.name, text)
        except UnsyncedError:
            logger.warning("%s is written; its directory is not synced", path)

    @staticmethod
    def _drop(path: Path) -> bool:
        """Delete *path*; say whether it is gone.  One that stays is logged."""
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logger.warning("could not delete the older file %s", path, exc_info=True)
            return False
        return True

    def _read_one(self, path: Path, *, repair: bool = True) -> list[Spilled]:
        """Return the readable entries of a shelf."""
        snapshot = self._read_snapshot(path, repair=repair)
        return self._entries(path, snapshot, repair=repair)

    def _read_snapshot(self, path: Path, *, repair: bool = True) -> _Snapshot:
        """Read raw entries, leaving I/O failures in place."""
        identity, mtime = self._fingerprint(path)
        try:
            return self._snapshot(path, identity)
        except FileNotFoundError:
            return _Snapshot()
        except OSError:
            logger.exception("the spill file %s cannot be read (I/O error)", path)
            self._unread[path] = (identity, mtime)
            return _Snapshot()
        except (ValueError, KeyError, TypeError):
            logger.exception("the spill file %s cannot be parsed", path)
            if repair:
                self._set_aside(path, "unreadable")
            return _Snapshot()

    def _entries(
        self, path: Path, snapshot: _Snapshot, *, repair: bool, rewrite: bool = True
    ) -> list[Spilled]:
        good: list[Spilled] = []
        bad: list[object] = []
        for item in snapshot.items:
            try:
                good.append(Spilled.model_validate(item))
            except ValidationError:
                bad.append(item)
        if bad and repair and self._quarantine(path, bad) and rewrite:
            try:
                self._replace(path, good, snapshot.seq, supersedes=snapshot.supersedes)
            except OSError:
                logger.critical("could not rewrite %s without the bad entries", path)
        return good

    @staticmethod
    def _snapshot(path: Path, identity: str | None) -> _Snapshot:
        """Decode the envelope without interpreting individual entries."""
        try:
            text = path.read_text()
        except FileNotFoundError:
            raise
        except OSError:
            text = path.read_text()  # once more: EIO and EMFILE are often momentary
        data = json.loads(text)
        items = data["spilled"]
        if not isinstance(items, list):
            msg = "spilled is not a list"
            raise TypeError(msg)
        seq = data.get("seq", 0)
        supersedes = data.get("supersedes")
        return _Snapshot(
            seq if isinstance(seq, int) else 0,
            cast("list[object]", items),
            identity,
            supersedes if isinstance(supersedes, str) else None,
        )

    def _quarantine(self, path: Path, bad: list[object]) -> bool:
        """Set unreadable entries aside; return whether they were saved.

        If they cannot be set aside they are kept in memory and written with every
        snapshot until they are, so that no write drops them.
        """
        messages = sum(_RawEntry(item).message_count() for item in bad)
        aside = self._unique(path, "corrupt")
        logger.error(
            "%d spilled sessions (%d messages) in %s cannot be read; set aside in "
            "%s: %s",
            len(bad),
            messages,
            path,
            aside,
            "; ".join(_RawEntry(item).describe() for item in bad),
        )
        try:
            replace_durably(aside.parent, aside.name, json.dumps({"spilled": bad}))
        except OSError:
            self._carried.extend(bad)
            self._carried_to = aside
            logger.critical(
                "could not set aside bad entries from %s; they are kept and written "
                "with every snapshot until they can be",
                path,
                exc_info=True,
            )
            return False
        return True

    def _settle_carried(self) -> None:
        """Try again to set aside the entries a write must otherwise carry."""
        aside = self._carried_to
        if not self._carried or aside is None:
            return
        try:
            text = json.dumps({"spilled": self._carried})
            replace_durably(aside.parent, aside.name, text)
        except OSError:
            return
        self._carried = []
        self._carried_to = None

    @classmethod
    def _set_aside(cls, path: Path, kind: str) -> None:
        """Move the whole file out of the way, under a name no file has had."""
        aside = cls._unique(path, kind)
        try:
            path.replace(aside)
        except OSError:
            logger.critical("could not move %s aside to %s", path, aside, exc_info=True)

    @staticmethod
    def _unique(path: Path, kind: str) -> Path:
        """Return a path beside *path* that no file has, so none is overwritten."""
        stamp = time.time_ns()
        while True:
            aside = path.with_name(f"{path.stem}.{kind}-{stamp}{path.suffix}")
            if not aside.exists():
                return aside
            stamp += 1
