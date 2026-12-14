"""Shared formatting helpers for tool output."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, Self, final

from wcwidth import wcwidth

# Table layout constants -------------------------------------------------------

TABLE_WIDTH = 80
_COL_SEP = "  "
HEADER_PREFIX = "\u25b6  "
ROW_PREFIX = "   "
_PREFIX_LEN = len(HEADER_PREFIX)
# Invariant: HEADER_PREFIX and ROW_PREFIX must be the same width
# for column alignment. Derived from HEADER_PREFIX, not hard-coded.
if len(HEADER_PREFIX) != len(ROW_PREFIX):  # pragma: no cover
    msg = f"HEADER_PREFIX ({len(HEADER_PREFIX)}) != ROW_PREFIX ({len(ROW_PREFIX)})"
    raise ValueError(msg)

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


# Column specification ---------------------------------------------------------


@dataclass(frozen=True)
class ColumnSpec:
    """Describes one column in a constrained-width table.

    A column with ``fixed=True`` (the default) grows to fit its content
    but never claims more than it needs.  Exactly one column per table
    should have ``fixed=False`` — it receives the remaining width budget
    and its content wraps when it exceeds that budget.
    """

    header: str
    min_width: int
    fixed: bool = True
    align: Literal["left", "right"] = "left"


# Helpers ----------------------------------------------------------------------


def format_idle(dt: datetime) -> str:
    """Format idle time matching BSD ``finger(1)`` / ``w(1)`` style.

    Examples: ``0m``, ``3m``, ``2h``, ``1d``, ``30d``
    """
    now = datetime.now(UTC)
    total_seconds = max(0, int((now - dt).total_seconds()))
    minutes = total_seconds // 60
    hours = minutes // 60
    days = hours // 24

    if days > 0:
        return f"{days}d"
    if hours > 0:
        return f"{hours}h"
    return f"{minutes}m"


def _char_width(ch: str) -> int:
    """Return one character's terminal cell width, never negative.

    ``wcwidth`` returns -1 for non-printable/control characters. Callers
    render only text that has already passed through :func:`terminal_safe`
    or ANSI-stripping, but clamp defensively rather than let a stray
    control character subtract from a width budget.
    """
    return max(wcwidth(ch), 0)


def visible_width(s: str) -> int:
    """Return the printable width of *s* in terminal cells (ANSI-aware).

    Sums each character's ``wcwidth`` cell count rather than counting code
    points, so CJK ideographs and most emoji — which render at two
    terminal cells — are not undercounted the way ``len()`` would
    undercount them.
    """
    return sum(_char_width(ch) for ch in _ANSI_RE.sub("", s))


def clip_to_width(text: str, width: int, *, ellipsis: str = "…") -> str:
    """Clip *text* to *width* terminal cells, appending *ellipsis* if clipped.

    Measures by cell width (:func:`visible_width`), not code points, so the
    clip boundary never straddles a wide glyph (CJK, emoji) and undercounts
    its contribution to the budget the way ``len()``-based clipping would.

    Raises :class:`ValueError` when a clip is actually needed but *width*
    is too narrow to hold even the ellipsis — the alternative is silently
    returning a result wider than the caller asked for, which breaks the
    function's own contract.

    The truncation walk strips ANSI escapes first, the same way
    :func:`visible_width` does, so a clip boundary landing inside a would-be
    escape sequence cannot emit a dangling, unterminated introducer ahead of
    the ellipsis.
    """
    if visible_width(text) <= width:
        return text
    if width < visible_width(ellipsis):
        msg = f"clip width {width} is narrower than the ellipsis {ellipsis!r}"
        raise ValueError(msg)
    budget = width - visible_width(ellipsis)
    out: list[str] = []
    out_width = 0
    for ch in _ANSI_RE.sub("", text):
        ch_width = _char_width(ch)
        if out_width + ch_width > budget:
            break
        out.append(ch)
        out_width += ch_width
    return "".join(out) + ellipsis


def terminal_safe(text: str) -> str:
    """Strip non-printable characters from remote-controlled text.

    Message bodies, wall text, sender names, plans, hostnames, and dirs all
    arrive from other users over the relay and are rendered straight to the
    terminal.  Dropping non-printable characters removes ESC (the ANSI/OSC
    introducer) and other C0/C1 controls, so a remote sender cannot inject
    cursor moves, prompt spoofing, line clears, or OSC 52 clipboard writes.
    Printable Unicode (letters, punctuation, emoji, spaces) is preserved.
    Applied at every render site — the output boundary — because a malicious
    client can bypass any input-side sanitization.

    Lives in the primitive layer so both the presentation helpers and the
    dependency-free types (``TalkNotification.sender_label``) can neutralise
    at their own boundary without importing the pydantic-backed models.
    """
    return "".join(ch for ch in text if ch.isprintable())


def last_component(path: str) -> str:
    """Return the last component of a path, or the original for short values.

    ``/Users/kai/projects/biff`` → ``biff``
    ``/biff/`` → ``biff``
    ``-`` → ``-``
    """
    stripped = path.rstrip("/")
    if not stripped or stripped == "-":
        return path
    return stripped.rsplit("/", 1)[-1]


# Table formatter --------------------------------------------------------------


def fmt_cell(text: str, width: int, align: Literal["left", "right"]) -> str:
    """Pad *text* to *width* using visible width (ANSI-aware).

    Public: used by :mod:`biff.formatting` for single-field alignment
    outside a full :func:`format_table` (e.g. the finger user header's
    two-column layout), not just internally by the table renderer.
    """
    padding = max(0, width - visible_width(text))
    if align == "right":
        return " " * padding + text
    return text + " " * padding


_WORD_OR_WHITESPACE_RE = re.compile(r"\S+|\s+")


def _break_long_word(word: str, width: int) -> list[str]:
    r"""Split *word* into chunks no wider than *width* terminal cells.

    A single unbroken run of wide glyphs (e.g. CJK with no spaces) is the
    case ``textwrap.wrap``'s code-point-based ``break_long_words`` gets
    wrong — it counts characters, not cells, so a wide-glyph run slips
    past the budget uncounted. This walks character-by-character summing
    :func:`visible_width` cells instead.

    A single glyph wider than *width* (e.g. a 2-cell CJK ideograph against
    a 1-cell budget) is still emitted whole, as its own oversized chunk —
    there is no narrower unit to split it into, so the budget is exceeded
    rather than the glyph dropped or corrupted.

    ANSI escapes are stripped up front, the same way :func:`visible_width`
    strips them before measuring — walking the raw, unstripped word would
    let a hard break land mid-escape (e.g. splitting ``\\x1b[31m`` into
    ``\\x1b[3`` and ``1m`` across two chunks) and corrupt the sequence.
    """
    chunks: list[str] = []
    chunk: list[str] = []
    chunk_width = 0
    for ch in _ANSI_RE.sub("", word):
        ch_width = _char_width(ch)
        if chunk and chunk_width + ch_width > width:
            chunks.append("".join(chunk))
            chunk = []
            chunk_width = 0
        chunk.append(ch)
        chunk_width += ch_width
    if chunk:
        chunks.append("".join(chunk))
    return chunks


@final
class _CellWrapper:
    """Fills lines of at most *width* terminal cells from a stream of tokens."""

    __slots__ = ("_line", "_line_width", "_lines", "_width")

    _width: int
    _lines: list[str]
    _line: list[str]
    _line_width: int

    def __new__(cls, width: int) -> Self:
        """Start with no lines, wrapping at *width* cells."""
        self = super().__new__(cls)
        self._width = width
        self._lines = []
        self._line = []
        self._line_width = 0
        return self

    def add(self, tok: str) -> None:
        """Place *tok* on the current line, breaking before it when it won't fit."""
        is_ws = tok.isspace()
        if is_ws and not self._line:
            return  # never start a line with whitespace
        tok_width = visible_width(tok)
        if self._line and self._line_width + tok_width > self._width:
            self._break_line()
            if is_ws:
                return  # whitespace landing on the break is dropped
        if tok_width > self._width and not is_ws:
            self._add_long_word(tok)
            return
        self._line.append(tok)
        self._line_width += tok_width

    def finish(self) -> list[str]:
        """Close the last line and return every line."""
        if self._line:
            self._break_line()
        return self._lines

    def _break_line(self) -> None:
        """Close the current line, which holds at least one token."""
        self._lines.append("".join(self._line))
        self._line = []
        self._line_width = 0

    def _add_long_word(self, word: str) -> None:
        """Hard-break *word*; its last chunk starts the next line."""
        chunks = _break_long_word(word, self._width)
        self._lines.extend(chunks[:-1])
        self._line = [chunks[-1]]
        self._line_width = visible_width(chunks[-1])


def wrap_cells(
    text: str, width: int, *, preserve_whitespace: bool = False
) -> list[str]:
    """Wrap *text* to *width* terminal cells.

    Mirrors :func:`textwrap.wrap` in spirit — lines break at whitespace,
    over-wide words hard-break — but measures every token by
    :func:`visible_width` (wcwidth cell count) instead of ``len()``, so
    CJK and emoji (which render at up to two cells) do not slip past the
    boundary the way code-point counting would let them.

    Set *preserve_whitespace* to keep internal whitespace runs verbatim,
    matching ``textwrap.wrap(replace_whitespace=False)``. The default
    collapses each whitespace run to a single space — stricter than
    ``textwrap.wrap``'s default, which only replaces individual whitespace
    characters (tabs, newlines) with a space and leaves multi-space runs
    at their original length. Whitespace landing exactly on a wrap
    boundary is always dropped, regardless of *preserve_whitespace* — only
    whitespace *within* a line survives.
    """
    tokens = _WORD_OR_WHITESPACE_RE.findall(text)
    if not preserve_whitespace:
        tokens = [" " if tok.isspace() else tok for tok in tokens]
    wrapper = _CellWrapper(max(width, 1))
    for tok in tokens:
        wrapper.add(tok)
    return wrapper.finish()


def _render_rows(
    specs: list[ColumnSpec],
    rows: list[list[str]],
    col_widths: list[int],
    var_idx: int | None,
    var_offset: int,
) -> list[str]:
    """Render data rows, wrapping the variable column when needed."""
    n = len(specs)
    output: list[str] = []
    indent = " " * var_offset

    for row in rows:
        if var_idx is None:
            cells = [fmt_cell(row[i], col_widths[i], specs[i].align) for i in range(n)]
            output.append(ROW_PREFIX + _COL_SEP.join(cells))
        else:
            chunks = wrap_cells(row[var_idx], col_widths[var_idx]) or [""]
            for chunk_i, chunk in enumerate(chunks):
                if chunk_i == 0:
                    cells = [
                        fmt_cell(
                            chunk if i == var_idx else row[i],
                            col_widths[i],
                            specs[i].align,
                        )
                        for i in range(n)
                    ]
                    output.append(ROW_PREFIX + _COL_SEP.join(cells))
                else:
                    output.append(indent + chunk)

    return output


def _variable_index(specs: list[ColumnSpec]) -> int | None:
    """Return the index of the one variable column, or None when all are fixed.

    Raises:
        ValueError: More than one column is variable.
    """
    var_idx: int | None = None
    for i, spec in enumerate(specs):
        if not spec.fixed:
            if var_idx is not None:
                msg = "format_table: at most one variable column allowed"
                raise ValueError(msg)
            var_idx = i
    return var_idx


def _column_widths(
    specs: list[ColumnSpec], rows: list[list[str]], var_idx: int | None
) -> list[int]:
    """Measure each column, then give the variable one the remaining budget."""
    col_widths: list[int] = []
    for i, spec in enumerate(specs):
        content_max = max(
            (visible_width(row[i]) for row in rows),
            default=0,
        )
        col_widths.append(max(spec.min_width, len(spec.header), content_max))
    if var_idx is not None:
        sep_total = len(_COL_SEP) * (len(specs) - 1)
        fixed_total = sum(w for i, w in enumerate(col_widths) if i != var_idx)
        budget = TABLE_WIDTH - _PREFIX_LEN - fixed_total - sep_total
        col_widths[var_idx] = max(specs[var_idx].min_width, budget)
    return col_widths


def format_table(specs: list[ColumnSpec], rows: list[list[str]]) -> str:
    r"""Render a constrained-width table with header and data rows.

    The table fits within :data:`TABLE_WIDTH` (80) columns.  Fixed
    columns grow to their content width.  The single variable column
    (``fixed=False``) receives the remaining width budget.  Variable
    column content that exceeds its allocation wraps onto continuation
    lines, indented to the variable column's start position.

    Returns ``▶  HEADER\\n   row\\n   row...`` format matching BSD
    ``w(1)`` style.
    """
    var_idx = _variable_index(specs)
    col_widths = _column_widths(specs, rows, var_idx)

    # The variable column start offset for continuation indentation.
    if var_idx is not None:
        var_offset = _PREFIX_LEN + sum(col_widths[:var_idx]) + len(_COL_SEP) * var_idx
    else:
        var_offset = 0

    # Render the header.
    header_cells = [
        fmt_cell(spec.header, col_widths[i], spec.align) for i, spec in enumerate(specs)
    ]
    header = HEADER_PREFIX + _COL_SEP.join(header_cells)

    # Render the rows with wrapping on the variable column.
    body = _render_rows(specs, rows, col_widths, var_idx, var_offset)
    return "\n".join([header, *body])
