"""Per-session handle file: ``<root>/<session_id>/handle``, private to the user."""

from __future__ import annotations

import tempfile
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from biff.wire.session_routing import SessionRouting

_DIR_MODE = 0o700


@dataclass(frozen=True, slots=True)
class SessionHandleStore:
    """Reads and writes the handle the SessionStart hook leaves for a session.

    The handle is the session key the opener registered.  The file is
    written through a temporary name and renamed into place, in directories
    that only the user can enter, as the caller-identity standard requires.
    ``SessionRouting`` has already checked ``session_id`` against
    ``[A-Za-z0-9_-]+``, so it is safe as a path component.

    The file reserves a stable lookup location for engine-session handles
    and SessionEnd handoffs (caller-identity standard, section 4.2.4).
    Runtime readers are not required to consume it.
    """

    root: Path

    def path(self, routing: SessionRouting) -> Path:
        """Location of *routing*'s handle file."""
        return self.root / routing.session_id / "handle"

    def write(self, routing: SessionRouting, handle: str) -> Path:
        """Store *handle* for *routing*, replacing any earlier value."""
        target = self.path(routing)
        for directory in (self.root, target.parent):
            directory.mkdir(parents=True, exist_ok=True)
            directory.chmod(_DIR_MODE)
        self._publish(target, handle)
        return target

    @staticmethod
    def _publish(target: Path, value: str) -> None:
        """Replace a stamp with a private file, never writing through a link."""
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
            tmp = Path(stream.name)
            try:
                stream.write(value.encode())
                stream.flush()
                tmp.replace(target)
            finally:
                tmp.unlink(missing_ok=True)

    def write_run(self, routing: SessionRouting, run: str) -> None:
        """Record which harness run wrote *routing*'s handle.

        ``claude --resume`` reuses the session id, so the id alone cannot tell two
        runs apart.
        """
        self._publish(self.path(routing).with_name("run"), run)

    def read_run(self, routing: SessionRouting) -> str:
        """Return the run that wrote the handle; ``""`` when none was recorded."""
        try:
            return self.path(routing).with_name("run").read_text()
        except FileNotFoundError:
            return ""

    def remove(self, routing: SessionRouting) -> None:
        """Delete *routing*'s handle and its directory; absent is not an error."""
        target = self.path(routing)
        target.with_name("run").unlink(missing_ok=True)
        target.unlink(missing_ok=True)
        # A directory that is gone or holds something else is left as it is.
        with suppress(OSError):
            target.parent.rmdir()

    def read(self, routing: SessionRouting) -> str | None:
        """Return the stored handle; ``None`` means this session was never opened."""
        try:
            return self.path(routing).read_text()
        except FileNotFoundError:
            return None
