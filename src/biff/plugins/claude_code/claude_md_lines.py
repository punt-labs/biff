"""The text rules for a bare ``@``-import line in a ``CLAUDE.md``.

Finds, inserts and removes one top-level import line in text, keeping every
other byte, the file's line endings and any code block verbatim. Reading and
writing the file is :mod:`biff.plugins.claude_code.claude_md`'s job.
"""

from __future__ import annotations

import re
from typing import Self, final

__all__ = ["UNCLOSED_FENCE", "ImportLines", "MarkdownText"]

UNCLOSED_FENCE = "CLAUDE.md ends inside an unclosed code fence; close it first"
_TOOL_IMPORT = re.compile(r"@\.punt-labs/(?:local/)?[^/\s]+/CLAUDE\.md")


@final
class MarkdownText:
    """What a ``CLAUDE.md`` line is: terminators, code fences and indented code."""

    __slots__ = ()

    @classmethod
    def is_left_open(cls, text: str) -> bool:
        """Whether *text* ends inside a code fence that never closes."""
        return cls._scan_fences(cls.physical_lines(text))[1] is not None

    @staticmethod
    def physical_lines(text: str) -> list[str]:
        """Split into physical lines, keeping each line's terminator."""
        return text.splitlines(keepends=True)

    @staticmethod
    def _parse_fence(line: str) -> tuple[str, int] | None:
        """Return ``(marker_char, run_length)`` if *line* is a fence delimiter.

        A fence delimiter is a run of three or more of a single marker char
        (a backtick or a tilde) after up to three leading spaces. An **indented**
        line (a tab, or four or more leading spaces) is an inert indented-code
        line, never a fence delimiter (§2.4). A backtick run followed later on
        the line by another backtick is an inline code span, not a fence: a
        backtick fence's info string cannot contain a backtick (CommonMark).
        Returns ``None`` otherwise.
        """
        bare = line.rstrip("\r\n")
        if bare.startswith("\t"):
            return None
        stripped = bare.lstrip(" ")
        if len(bare) - len(stripped) >= 4:
            return None
        if not stripped or stripped[0] not in "`~":
            return None
        marker = stripped[0]
        run = len(stripped) - len(stripped.lstrip(marker))
        if run < 3 or (marker == "`" and "`" in stripped[run:]):
            return None
        return marker, run

    @classmethod
    def _fenced_ranges(cls, lines: list[str]) -> list[tuple[int, int]]:
        """Return ``(open_idx, close_idx)`` index pairs of fenced blocks.

        A fence that never closes runs to the last line, as in CommonMark.
        """
        ranges, open_at = cls._scan_fences(lines)
        if open_at is not None:
            ranges.append((open_at, len(lines) - 1))
        return ranges

    @classmethod
    def _scan_fences(cls, lines: list[str]) -> tuple[list[tuple[int, int]], int | None]:
        """Return the matched fenced blocks and the index of an opener left open.

        A block opened by a run of *N* of a marker closes only on a later
        **same-marker** delimiter of length ``>= N`` (CommonMark); a mismatched
        marker, a shorter run, or a run followed by an info string (valid on an
        opener only) is content, not a close, so an inner ``~~~`` or
        ```` ```python ```` in a ```` ``` ```` block never toggles the state.
        An opener that never closes is returned separately: Claude Code's
        Markdown lexer treats it as running to the end of the file, so a line
        after it is fenced.
        Blocks do not nest — once open, every line up to the matching
        close is content.
        """
        ranges: list[tuple[int, int]] = []
        open_at: int | None = None
        open_marker = ""
        open_len = 0
        for i, line in enumerate(lines):
            fence = cls._parse_fence(line)
            if open_at is None:
                if fence is not None:
                    open_at, (open_marker, open_len) = i, fence
            elif (
                fence is not None
                and fence[0] == open_marker
                and fence[1] >= open_len
                and not line.rstrip("\r\n").lstrip(" ")[fence[1] :].strip(" ")
            ):
                ranges.append((open_at, i))
                open_at = None
        return ranges, open_at

    @classmethod
    def top_level_flags(cls, lines: list[str]) -> list[bool]:
        """Flag each line ``True`` when it is top-level (not in a code block).

        A line is non-top-level when it lies inside a fenced block
        (:meth:`_fenced_ranges`, including one that never closes) or is
        itself an indented code-block line — a tab or four or more leading
        spaces (§2.4). biff's own import line is
        written at column 0 with no info string, so it is top-level by
        construction unless it sits inside a fenced block.
        """
        inside: set[int] = set()
        for open_idx, close_idx in cls._fenced_ranges(lines):
            # Content and the closing delimiter are inside; the opener is not.
            inside.update(range(open_idx + 1, close_idx + 1))
        flags: list[bool] = []
        for i, line in enumerate(lines):
            leading_spaces = len(line) - len(line.lstrip(" "))
            indented = line.startswith("\t") or leading_spaces >= 4
            flags.append(i not in inside and not indented)
        return flags

    @staticmethod
    def detect_eol(text: str) -> str:
        r"""Return the host file's EOL convention, defaulting to ``\\n``."""
        crlf = text.find("\r\n")
        lf = text.find("\n")
        cr = text.find("\r")
        if crlf != -1 and crlf == lf - 1:
            return "\r\n"
        if lf != -1 and (cr == -1 or lf < cr):
            return "\n"
        if cr != -1:
            return "\r"
        return "\n"


@final
class ImportLines:
    """One bare ``@``-import line and the rules for placing it in a document."""

    __slots__ = ("_import_line",)

    _import_line: str

    def __new__(cls, import_line: str) -> Self:
        """Hold *import_line* after checking it is a lone top-level ``@`` line.

        Raises:
            ValueError: The import line is empty, multiline, or not an @ import.
        """
        cls._validate(import_line)
        self = super().__new__(cls)
        self._import_line = import_line
        return self

    def present(self, text: str) -> bool:
        """Return ``True`` when a top-level line matches the import line."""
        lines = MarkdownText.physical_lines(text)
        flags = MarkdownText.top_level_flags(lines)
        return any(
            top and line.rstrip("\r\n") == self._import_line
            for line, top in zip(lines, flags, strict=True)
        )

    def inserted(self, text: str) -> str:
        """Insert in sorted position without moving any existing host lines."""
        eol = MarkdownText.detect_eol(text)
        lines = MarkdownText.physical_lines(text)
        position = len(lines)
        for i, (line, top) in enumerate(
            zip(lines, MarkdownText.top_level_flags(lines), strict=True)
        ):
            bare = line.rstrip("\r\n")
            if top and _TOOL_IMPORT.fullmatch(bare):
                if bare > self._import_line:
                    position = i
                    break
                position = i + 1
        prefix = "".join(lines[:position])
        if prefix and not prefix.endswith(("\n", "\r")):
            prefix += eol
        return f"{prefix}{self._import_line}{eol}{''.join(lines[position:])}"

    def removed(self, text: str) -> str:
        """Return *text* with every top-level occurrence of the line removed."""
        lines = MarkdownText.physical_lines(text)
        flags = MarkdownText.top_level_flags(lines)
        kept = [
            line
            for line, top in zip(lines, flags, strict=True)
            if not (top and line.rstrip("\r\n") == self._import_line)
        ]
        return "".join(kept)

    @staticmethod
    def _validate(import_line: str) -> None:
        """Raise ``ValueError`` unless *import_line* is a lone top-level ``@`` line.

        Validated at the construction boundary (PY-EH-1): the line is spliced
        into the host file verbatim, so a padded, multi-line, or non-``@`` value
        would inject a duplicate, a blank line, or inert markdown.
        """
        if not import_line or import_line.isspace():
            raise ValueError("import line must be non-empty")
        if "\n" in import_line or "\r" in import_line:
            raise ValueError(f"import line must be a single line: {import_line!r}")
        if import_line != import_line.strip():
            raise ValueError(
                f"import line must have no leading/trailing whitespace: {import_line!r}"
            )
        if not import_line.startswith("@"):
            raise ValueError(f"import line must begin with '@': {import_line!r}")
