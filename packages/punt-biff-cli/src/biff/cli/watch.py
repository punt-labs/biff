"""``biff watch``: print one JSON line per arrival summary biffd pushes."""

from __future__ import annotations

import asyncio
import json
import os
import select
import signal
import sys
from typing import TYPE_CHECKING, Self, final

from biff.cli.daemon import DaemonCommand
from biff.client.errors import ConnectionLostError
from biff.commands.safe_lines import SafeLines

if TYPE_CHECKING:
    from collections.abc import Callable

    from biff.client.notices.stream import Notice, NoticeStream

__all__ = ["WatchCommand"]

_STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM)
_POLL_SECONDS = 0.5
"""How often a watch with no event to print checks that its reader is still there."""


def _always_present() -> bool:
    """Say that a reader is there; the default for a watch with no pipe to check."""
    return True


@final
class WatchCommand:
    """Subscribes to biffd as this invocation's session and prints each event.

    A line is ``{"seq", "kind", "data"}``: an initial count then notice kinds.
    The watch ends on SIGINT or SIGTERM, when stdout closes,
    and when the connection is lost.
    """

    __slots__ = ("_command", "_out", "_reader_present")

    _command: DaemonCommand
    _out: Callable[[str], None]
    _reader_present: Callable[[], bool]

    def __new__(
        cls,
        command: DaemonCommand,
        out: Callable[[str], None],
        reader_present: Callable[[], bool] = _always_present,
    ) -> Self:
        """Watch as *command*'s session, handing each line to *out*.

        *out* raises ``BrokenPipeError`` when nothing is reading its output.
        *reader_present* is asked while no event arrives, because a reader that
        left (``biff watch | head -n 1``) is otherwise found only by the next
        write, which may be hours away.
        """
        self = super().__new__(cls)
        self._command = command
        self._out = out
        self._reader_present = reader_present
        return self

    @classmethod
    async def watch_this_process(
        cls,
        user_override: str | None,
        session_ref: str | None,
        client_id: str | None = None,
    ) -> int:
        """Watch as this process's session, printing to stdout; return the status."""
        try:
            command = DaemonCommand.for_this_process(user_override, session_ref)
        except DaemonCommand.FAILURES as exc:
            return cls._failed(f"Error: {exc}")
        watcher = cls(command, cls._write_stdout, cls._stdout_has_reader)
        return await watcher.run(client_id=client_id)

    async def run(self, *, client_id: str | None = None) -> int:
        """Watch until the end and return the exit status."""
        try:
            # A held Talk read joins this same run. Establish it before the
            # first cursor is keyed so a later read cannot strand the cursor.
            client, _ = await self._command.open(hold_talk=client_id is not None)
        except DaemonCommand.FAILURES as exc:
            return self._failed(f"Error: {exc}")
        try:
            try:
                stream = await client.watch(client_id=client_id)
            except DaemonCommand.FAILURES as exc:
                hint = "; watcher ID may be already in use" if client_id else ""
                return self._failed(f"Error: {exc}{hint}")
            stop = asyncio.Event()
            loop = asyncio.get_running_loop()
            for sig in _STOP_SIGNALS:
                loop.add_signal_handler(sig, stop.set)
            stopped = asyncio.create_task(stop.wait())
            try:
                return await self._print_until(stream, stopped)
            finally:
                for sig in _STOP_SIGNALS:
                    loop.remove_signal_handler(sig)
                stopped.cancel()
                await stream.close()
        finally:
            await client.close()

    async def _print_until(
        self, client: NoticeStream, stopped: asyncio.Task[bool]
    ) -> int:
        arrival = asyncio.create_task(client.next_event())
        try:
            while True:
                await asyncio.wait(
                    {arrival, stopped},
                    timeout=_POLL_SECONDS,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if stopped.done() or not self._reader_present():
                    return 0
                if not arrival.done():
                    continue
                try:
                    self._out(self._line(arrival.result()))
                except BrokenPipeError:
                    return 0
                except ConnectionLostError as exc:
                    return self._failed(f"biffd connection lost: {exc}")
                arrival = asyncio.create_task(client.next_event())
        finally:
            arrival.cancel()

    @staticmethod
    def _line(event: Notice) -> str:
        return json.dumps({"seq": event.seq, "kind": event.kind, "data": event.data})

    @staticmethod
    def _failed(message: str) -> int:
        """Print why the watch ended, each line of biffd's text cleaned; return 1."""
        sys.stderr.write(f"{SafeLines(message)}\n")
        sys.stderr.flush()
        return 1

    @staticmethod
    def _stdout_has_reader() -> bool:
        """Whether stdout still has a reader: a pipe whose read end closed has none."""
        poller = select.poll()
        try:
            # macOS reports a closed pipe's HUP only when watching for writes.
            # Ignore ordinary writability: a full pipe still has a reader.
            poller.register(sys.stdout.fileno(), select.POLLOUT)
            events = poller.poll(0)
        except (ValueError, OSError):
            return False  # stdout itself is closed
        return not any(mask & (select.POLLERR | select.POLLHUP) for _, mask in events)

    @staticmethod
    def _write_stdout(line: str) -> None:
        try:
            sys.stdout.write(line + "\n")
            sys.stdout.flush()
        except BrokenPipeError:
            # Point stdout at nothing so the interpreter's exit flush is quiet.
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
            raise
