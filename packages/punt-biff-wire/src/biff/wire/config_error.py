"""The failure of reading one biff config file."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from fastmcp.exceptions import ToolError

from biff.wire.config_failure import ConfigFailure

if TYPE_CHECKING:
    from pathlib import Path

    import yaml

__all__ = ["ConfigFileError"]


@final
class ConfigFileError(ToolError):
    """A config file exists that biff cannot use, so it names the file and why.

    A ToolError so a tool call that reads config fails with this text and the
    server keeps serving; a SystemExit would end the whole process, which only
    a command that has not started anything may do (see :meth:`as_exit`).  The
    text is authored here: the file, and a reason that never repeats what the
    file held, since a config file can carry a relay token.
    """

    @classmethod
    def unreadable(cls, path: Path, exc: OSError) -> Self:
        """Return the error for a file or directory the OS refused to read."""
        return cls(f"Cannot read {exc.filename or path}: {exc.strerror}")

    @classmethod
    def not_utf8(cls, path: Path) -> Self:
        """Return the error for a file that is not valid UTF-8."""
        return cls(f"Cannot read {path}: not valid UTF-8")

    @classmethod
    def malformed(cls, path: Path, exc: yaml.YAMLError) -> Self:
        """Return the error for a file whose YAML does not parse."""
        return cls(f"Failed to parse {path}: {ConfigFailure.of_yaml(exc)}")

    @classmethod
    def invalid_value(cls, path: Path) -> Self:
        """Return the error for a value YAML parsed but Python cannot build."""
        return cls(f"Failed to parse {path}: invalid value in YAML")

    @classmethod
    def not_a_mapping(cls, path: Path, found: object) -> Self:
        """Return the error for a file whose YAML is not a mapping of settings."""
        return cls(
            f"Cannot use {path}: expected a mapping of settings, "
            f"found {type(found).__name__}"
        )

    def as_exit(self) -> SystemExit:
        """Return the exit a command raises for this error before it starts."""
        return SystemExit(f"{self}\nFix its permissions or contents, or remove it.")
