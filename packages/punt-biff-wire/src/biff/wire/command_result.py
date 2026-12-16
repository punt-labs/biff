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

        A command that keeps no notes has none.

        Raises:
            TypeError: The result lists notes that are not a list of text.
        """
        data = self.json_data
        if not isinstance(data, dict) or "notes" not in data:
            return ()
        # The data is untyped: a dict's values and a list's items are unchecked.
        notes = cast("dict[str, object]", data)["notes"]
        if not isinstance(notes, list) or not all(
            isinstance(note, str) for note in cast("list[object]", notes)
        ):
            msg = f"a result's notes must be a list of text, not {notes!r}"
            raise TypeError(msg)
        return tuple(cast("list[str]", notes))

    @property
    def joined(self) -> bool:
        """Whether a talk reply left the caller in the talk it addressed.

        An accept that went keeps the caller in that talk even when its line
        failed, so a client may enter the conversation despite ``error``; a
        refusal names another talk and must not.  False for any other result.
        """
        return self._joined_says() is True

    @property
    def joined_nothing(self) -> bool:
        """Whether a talk reply says, itself, that it joined no talk.

        An accept that connected nothing says so: the talk it addressed may be
        our own invite, which belongs to the call that sent it.
        """
        return self._joined_says() is False

    def _joined_says(self) -> object:
        """Return the reply's own ``joined`` value, or ``None`` when it states none."""
        data = self.json_data
        if not isinstance(data, dict):
            return None
        return cast("dict[str, object]", data).get("joined")
