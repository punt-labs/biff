"""Describe a configuration failure by its place and reason, never by a value."""

from __future__ import annotations

from typing import final

import yaml
from pydantic import ValidationError

__all__ = ["ConfigFailure"]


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
        """Return the problem and its line and column, without the line's text."""
        if isinstance(exc, yaml.MarkedYAMLError):
            mark = exc.problem_mark
            where = f" (line {mark.line + 1}, column {mark.column + 1})" if mark else ""
            return f"{exc.problem or 'invalid YAML'}{where}"
        return "invalid YAML"

    @staticmethod
    def describe(exc: BaseException) -> str:
        """Return what to say of *exc*: a field and a reason, no input."""
        if isinstance(exc, ValidationError):
            return "; ".join(
                f"{'.'.join(map(str, e['loc']))}: {e['msg']}"
                for e in exc.errors(
                    include_input=False, include_url=False, include_context=False
                )
            )
        if isinstance(exc, yaml.YAMLError):
            return ConfigFailure.of_yaml(exc)
        if isinstance(exc, SystemExit):
            return "no usable configuration" if exc.code is None else str(exc.code)
        return str(exc)
