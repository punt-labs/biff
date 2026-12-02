"""Command result type for the library API.

Every command function returns a ``CommandResult``. The CLI adapter
interprets it (JSON vs human text, exit codes); library callers
inspect the fields directly.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import cast


@dataclass(frozen=True)
class CommandResult:
    """Outcome of a command invocation.

    Attributes:
        text: Human-readable output.
        json_data: JSON-serializable payload; ``None`` means use *text*.
        error: ``True`` signals exit code 1 in CLI, inspectable in library.
    """

    text: str
    json_data: object = field(default=None)
    error: bool = False

    @property
    def notes(self) -> tuple[str, ...]:
        """The notes a talk reply lists apart from its text; none for any other.

        A reply from an older biffd, or a command that keeps no notes, has none.
        """
        data = self.json_data
        if not isinstance(data, dict):
            return ()
        # JSON from the wire: a dict's keys and a list's items are unchecked.
        notes = cast("dict[str, object]", data).get("notes")
        if not isinstance(notes, list):
            return ()
        return tuple(str(note) for note in cast("list[object]", notes))
