"""Describe a configuration failure by its place and reason, never by a value."""

from __future__ import annotations

import stat
from enum import Enum
from pathlib import Path
from typing import Final, final

import yaml
import yaml.composer
import yaml.constructor
import yaml.parser
import yaml.reader
import yaml.scanner
from pydantic import ValidationError

__all__ = [
    "ConfigFailure",
    "FileProblem",
]

# Most specific first; the words are ours, so they cannot carry the file's text.
_YAML_PHRASES: Final[tuple[tuple[type[yaml.YAMLError], str], ...]] = (
    (yaml.reader.ReaderError, "invalid characters in YAML"),
    (yaml.scanner.ScannerError, "invalid YAML syntax"),
    (yaml.parser.ParserError, "invalid YAML structure"),
    (yaml.composer.ComposerError, "invalid YAML alias or anchor"),
    (yaml.constructor.ConstructorError, "invalid YAML tag"),
)


class FileProblem(Enum):
    """What is wrong with a file a setting names."""

    NONE = ""
    MISSING = "must name a file that exists."
    DENIED = "names a file that biff has no permission to read."


@final
class ConfigFailure:
    """How a configuration failure is worded wherever it is shown.

    A config file can hold a relay token, and a parser or a validator quotes
    what it read: a YAML error prints the line, a validation error prints the
    input.  The text reaches the log, the model and, through biffd, every
    client, so one place words every failure and none repeats a value.
    """

    @staticmethod
    def of_yaml(exc: yaml.YAMLError) -> str:
        """Return a fixed phrase for the kind of failure and its line and column.

        PyYAML's own problem text quotes the file: an undefined alias or a tag
        names itself, an escape error gives the character.  Only the class of the
        exception and the position it names are used, never its words.
        """
        phrase = next(
            (said for kind, said in _YAML_PHRASES if isinstance(exc, kind)),
            "invalid YAML",
        )
        if isinstance(exc, yaml.MarkedYAMLError) and (mark := exc.problem_mark):
            return f"{phrase} (line {mark.line + 1}, column {mark.column + 1})"
        return phrase

    @staticmethod
    def of_validation(exc: ValidationError) -> str:
        """Return the fields that failed, and nothing a validator said."""
        fields = ", ".join(
            ".".join(map(str, e["loc"]))
            for e in exc.errors(
                include_input=False, include_url=False, include_context=False
            )
        )
        return f"invalid value at {fields}"

    @staticmethod
    def file_problem(raw: str) -> FileProblem:
        """Return what is wrong with the file *raw*, a setting's value, names.

        A probe the filesystem refuses (a component over 255 bytes, a NUL, a
        loop) is a missing file: the error text of such a probe holds the whole
        value, which may be a credential put where a path belongs.  Only a refusal
        for want of permission is told apart.
        """
        try:
            # stat, not is_file: is_file answers False for EACCES on Python 3.14.
            mode = Path(raw).stat().st_mode
        except PermissionError:
            return FileProblem.DENIED
        except (OSError, ValueError):
            return FileProblem.MISSING
        return FileProblem.NONE if stat.S_ISREG(mode) else FileProblem.MISSING

    @staticmethod
    def is_bug(exc: BaseException) -> bool:
        """Return whether *exc* is none of the failures a bad file is known to cause."""
        return not isinstance(exc, ValidationError | yaml.YAMLError | SystemExit)

    @staticmethod
    def of_exit(exc: SystemExit) -> str:
        """Return the text of an exit the loader raised.

        Every ``SystemExit`` message of the loaders is authored in biff and
        names a variable or a file kind, never a value, so it is shown as is.
        """
        return "no usable configuration" if exc.code is None else str(exc.code)

    @staticmethod
    def describe(exc: BaseException) -> str:
        """Return what to say of *exc*: a field and a reason, no input."""
        if isinstance(exc, ValidationError):
            return ConfigFailure.of_validation(exc)
        if isinstance(exc, yaml.YAMLError):
            return ConfigFailure.of_yaml(exc)
        if isinstance(exc, SystemExit):
            return ConfigFailure.of_exit(exc)
        # Any other failure is its kind alone: its text can hold what was read.
        return f"invalid configuration ({type(exc).__name__})"
