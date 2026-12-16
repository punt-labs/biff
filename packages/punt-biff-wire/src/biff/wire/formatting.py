"""Domain-level formatting functions for biff output.

Shared by both MCP tool modules and CLI commands. These compose
the primitive table/column layer in ``biff.wire._formatting``
into tool-specific output: who tables, finger blocks and talk lines.
Wall banners live in ``biff.wire.wall_format``; the last-history and read
tables in ``biff.daemon.domain.history_format``.

The primitive layer (``ColumnSpec``, ``format_table``, ``format_idle``)
lives in ``biff.wire._formatting``.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import UTC, datetime

from biff.wire._formatting import (
    HEADER_PREFIX,
    ROW_PREFIX,
    TABLE_WIDTH,
    ColumnSpec,
    clip_to_width,
    fmt_cell,
    format_idle,
    format_table,
    terminal_safe,
    visible_width,
    wrap_cells,
)
from biff.wire.models import UserSession
from biff.wire.presence_liveness import dead_sessions
from biff.wire.repo_label import RepoLabel
from biff.wire.role_entry import RoleEntry
from biff.wire.sender_text import SenderText
from biff.wire.tty import format_address, is_talk_address
from biff.wire.who_columns import WhoColumns

logger = logging.getLogger(__name__)

# Wrap budget for free-form text rendered under the standard ROW_PREFIX
# indent (the finger Host:/Dir: line, talk echoes).
_ROW_TEXT_WIDTH = TABLE_WIDTH - len(ROW_PREFIX)

__all__ = [
    "WHO_SPECS",
    "address_label",
    "dead_sessions_summary",
    "format_finger",
    "format_finger_multi",
    "format_talk_echo",
    "format_talk_end",
    "format_talk_line",
    "format_user_header",
    "format_who",
    "header_line",
    "log_dead_sessions",
    "sanitized_address",
    "sanitized_sender",
    "visible_text",
]

# Never wrap a talk body narrower than this, however long the sender
# label + timestamp lead grows.
_TALK_WRAP_MIN = 24

# Cap the rendered sender label so a forged, boundary-slipped label can never
# drive the per-line wrap indent (defense in depth for the O(label x body)
# amplification — see TalkNotification.from_payload).
_MAX_LABEL_WIDTH = 40

# clip_to_width (via _truncate) only clips when visible_width(text) exceeds
# the cell-width budget — a label built entirely of zero-cell code points
# (combining marks, variation selectors) has visible_width == 0 no matter how
# many characters it holds, so the cell-width axis alone never triggers a
# clip. Bounding raw character count closes that gap independently of which
# axis — cells or code points — a forged payload tries to exploit. Sized a
# few times over _MAX_LABEL_WIDTH so legitimate wide-glyph content (CJK,
# emoji, which need one code point per cell) is never cut before the
# cell-width clip gets a chance to run.
_MAX_LABEL_CHARS = _MAX_LABEL_WIDTH * 4

# format_user_header's two-column "Login: ... Name: ..." layout — fmt_cell
# pads the left column to this width but never truncates, so the left
# column's content must be pre-clipped or an unbounded field renders one
# unbounded line instead of a fixed-width column.
_LOGIN_COL_WIDTH = 38


def _truncate(text: str, width: int) -> str:
    """Return *text* clipped to *width* terminal cells, ending with an ellipsis.

    Delegates to :func:`biff.wire._formatting.clip_to_width` so labels clip on the
    same wcwidth cell-width basis as the table primitives and
    :func:`format_talk_line`'s wrap — a wide glyph (CJK, emoji) at the clip
    boundary is never undercounted the way code-point ``len()`` would
    undercount it.
    """
    return clip_to_width(text, width)


def _sanitized_label(from_user: str, from_tty: str, tty_format: str) -> str:
    """Neutralise, compose, and clip a sender/identity label as one unit.

    Shared by :func:`sanitized_sender` (``"user (tty)"``, for headers) and
    :func:`sanitized_address` (``"user:tty"``, for copy-pasteable reply
    addresses) — both compose two wire fields with no ``max_length`` and
    both must clip the WHOLE composed string, not just *from_user*, or the
    cap is defeated by concatenating an unbounded *from_tty* after it.
    *tty_format* is a ``str.format``-style template taking the sanitised
    user then the sanitised tty, e.g. ``"{} ({})"`` or ``"{}:{}"``.

    Bounded on two independent axes: :data:`_MAX_LABEL_CHARS` caps raw
    character count before :data:`_MAX_LABEL_WIDTH` caps terminal cell
    width, so a label made entirely of zero-cell code points (combining
    marks, variation selectors) cannot sail through unbounded just because
    it is zero-width by construction — see :func:`clip_to_width`.
    """
    label = terminal_safe(from_user)
    if from_tty:
        label = tty_format.format(label, terminal_safe(from_tty))
    return _truncate(label[:_MAX_LABEL_CHARS], _MAX_LABEL_WIDTH)


def sanitized_sender(from_user: str, from_tty: str = "") -> str:
    """Return a wall/talk sender label safe to fold into a wrap-width budget.

    Neutralises *from_user* — and *from_tty*, when given — via
    :func:`terminal_safe`, composes ``"user (tty)"`` when a tty is present,
    then clips the WHOLE composed string to :data:`_MAX_LABEL_WIDTH`.

    Neither ``WallPost.from_user`` nor ``WallPost.from_tty`` carries a
    ``max_length`` on the wire. Clipping only the ``from_user`` piece and
    then concatenating an unbounded ``from_tty`` after it defeats the cap —
    the combined label is exactly as unboundable as an uncapped
    ``from_user`` alone, and collapses a caller's wrap-width budget toward 1
    the same way (the O(label x body) amplification
    :func:`format_talk_line` already guards against). Every render site
    that folds a sender into a header line or a wrap-width budget must clip
    through this one function rather than reimplement the two-step
    transform.
    """
    return _sanitized_label(from_user, from_tty, "{} ({})")


def address_label(user: str, tty: str = "") -> str:
    """Return ``user:tty`` as it is written when ``talk`` resolves it, else quoted.

    A column of addresses is for copying into ``/write`` and ``talk``, so an address
    that fits their grammar (:func:`biff.wire.tty.is_talk_address`) and was not
    clipped stays bare.  Any other is another user's free text: it is shown quoted,
    bounded and on one line, where it cannot read as a sentence to a model.
    """
    address = format_address(user, tty or None)
    if is_talk_address(user, tty) and visible_width(address) <= _MAX_LABEL_WIDTH:
        return address  # the raw text fits the grammar, so nothing was hidden in it
    return SenderText.quoted(address)


def sanitized_address(from_user: str, from_tty: str = "") -> str:
    """Return a copy-pasteable ``user:tty`` address, bounded like ``sanitized_sender``.

    ``who``/``last``/``read`` render a ``user:tty`` reply address — for
    pasting straight into ``/write`` — rather than :func:`sanitized_sender`'s
    ``user (tty)`` header form, but the underlying hazard is identical:
    ``UserSession.user``/``tty_name``, ``SessionEvent.user``/``tty_name``,
    and ``Message.from_user``/``from_tty`` all lack a ``max_length`` on the
    wire. Every table these addresses render into (``WHO_SPECS``,
    ``LAST_SPECS``, ``READ_SPECS``) either widens a *fixed* column for
    every row from the longest cell in the table
    (:func:`~biff.wire._formatting.format_table`'s fixed-column sizing), or — for
    ``READ_SPECS``'s variable ``MESSAGE`` column — collapses the shared wrap
    budget toward its floor, multiplying the damage across every row in the
    table rather than just the forged one. Clipping the whole composed
    address bounds both failure modes the same way
    :func:`sanitized_sender` already does for wall/talk headers.
    """
    return _sanitized_label(from_user, from_tty, "{}:{}")


# Two distinct fallbacks for two distinct failure modes. Both cover a body
# that is non-empty on the wire but renders as nothing visible — a
# confirmation or read-back must never silently swallow the sender's
# entire message and look like it succeeded, or like nothing arrived.
#
# terminal_safe actually removed characters (control/escape bytes) and
# nothing printable survived:
_NO_PRINTABLE_TEXT = "(message contained no printable text)"
# terminal_safe changed nothing — the text was whitespace-only to begin
# with. Saying "no printable text" here would be false: whitespace *is*
# printable (str.isprintable() is True for spaces), nothing was stripped,
# the text just has nothing visible to show.
_NO_VISIBLE_CONTENT = "(message had no visible content)"

# The finger "Plan:" body hangs one level deeper than ROW_PREFIX.
_PLAN_INDENT = "    "
_PLAN_TEXT_WIDTH = TABLE_WIDTH - len(_PLAN_INDENT)
_PLAN_QUOTED_WIDTH = 400  # characters of a plan that are kept, in quotes


def header_line(text: str) -> str:
    """Return *text* led by the ``▶`` header marker every biff block opens with."""
    return f"{HEADER_PREFIX}{text}"


def visible_text(raw: str) -> str:
    """Return *raw* neutralised by :func:`terminal_safe`, or an honest fallback.

    Every render site that echoes remote-controlled text back to a human —
    a wall banner, a talk confirmation, a plan read-back — shares the same
    question: does this text have a glyph worth showing, and if not, why
    not?  There are two distinct reasons, and conflating them produces a
    false claim:

    * :func:`terminal_safe` left something behind with nonzero terminal
      width once surrounding whitespace is discounted
      (:func:`visible_width` of the stripped text > 0) — there is content,
      report it as-is.  Otherwise there is nothing visible, and the
      reason splits in two:

      * :func:`terminal_safe` left *something* behind, but it renders no
        glyph — e.g. *raw* was whitespace-only to begin with (spaces
        survive filtering; a blank cell isn't a shown glyph), or *raw*
        was combining marks / variation selectors with no base character
        to attach to.  These are ``str.isprintable()`` and not
        whitespace, so they survive both filtering and ``.strip()``, but
        carry zero terminal width — :func:`visible_width` catches them
        where ``.strip()`` truthiness would not.  Reported as
        :data:`_NO_VISIBLE_CONTENT`.
      * :func:`terminal_safe` left nothing behind at all — *raw* was
        empty, or every character in it was control/escape and got
        stripped.  Reported as :data:`_NO_PRINTABLE_TEXT`.

    :func:`visible_width` — not ``str.strip()`` truthiness alone — is the
    discriminator, because it is the same terminal-cell metric this
    module already trusts for wrap and clip decisions; a string can be
    non-empty and non-whitespace under ``.strip()`` while still occupying
    zero cells (combining marks, variation selectors).

    Callers that treat an empty *raw* as a deliberate, meaningful choice
    (e.g. ``/plan ""`` clearing a plan) must check that case themselves
    before calling this — an empty string here is reported the same as
    any other invisible text, not passed through blank.
    """
    safe = terminal_safe(raw)
    if visible_width(safe.strip()) > 0:
        return safe
    if not safe:
        return _NO_PRINTABLE_TEXT
    return _NO_VISIBLE_CONTENT


# ---------------------------------------------------------------------------
# /who — session list
# ---------------------------------------------------------------------------

WHO_SPECS: list[ColumnSpec] = [
    ColumnSpec("NAME", min_width=10),
    ColumnSpec("K", min_width=1),
    ColumnSpec("MGR", min_width=3),
    ColumnSpec("NPUB", min_width=4),
    ColumnSpec("REPO", min_width=4),
    ColumnSpec("IDLE", min_width=4),
    ColumnSpec("S", min_width=1),
    ColumnSpec("P", min_width=1),
    ColumnSpec("HOST", min_width=4),
]


def _format_who_name(s: UserSession) -> str:
    """Render a session as a copy-pasteable address for ``/write``.

    Routed through :func:`sanitized_address` — ``UserSession.user`` and
    ``tty_name`` carry no ``max_length`` on the wire, and NAME is a
    *fixed* :data:`WHO_SPECS` column, so an unbounded value here would
    widen every row in the table, not just the forged session's own row.
    """
    tty = s.tty_name or (s.tty[:8] if s.tty else "")
    return address_label(s.user, tty)


def _format_who_kind(s: UserSession) -> str:
    """Render a kind tag for the ``/who`` table. Empty for humans."""
    if s.kind == "agent":
        return "[A]"
    return ""


def format_who(
    sessions: list[UserSession], keys: Mapping[str, str] | None = None
) -> str:
    """Build a columnar table matching BSD ``w(1)`` style.

    The NAME column renders exactly ``user:tty`` so agents can copy the
    address directly into ``/write``.  The MGR column, third after ``K``,
    names the human behind an agent (see :meth:`WhoColumns.manager`); it is blank for
    human rows and hidden when no row has a value.  The NPUB column shows the
    short published (unverified) npub that *keys* (user handle to npub) holds
    for the row's user, and is hidden when no row's user has one.
    P column shows ``+`` if the
    session has a plan, ``-`` otherwise.  Use ``/finger user`` to
    see the full plan text.

    ``UserSession.hostname`` has no ``max_length`` on the wire either, and
    HOST is a *fixed* column like NAME — clipped via ``_truncate`` for the
    same reason :func:`_format_who_name` routes through
    :func:`sanitized_address`.
    """
    hidden, extras = WhoColumns(keys).layout(sessions)
    rows: list[list[str]] = [
        [
            _format_who_name(s),
            _format_who_kind(s),
            *extra,
            str(RepoLabel(s.repo)) or "-",
            format_idle(s.last_tool_at),
            "+" if s.biff_enabled else "-",
            "+" if s.plan else "-",
            SenderText.token(s.hostname) if s.hostname else "-",
        ]
        for s, extra in zip(sessions, extras, strict=True)
    ]
    return format_table([c for c in WHO_SPECS if c.header not in hidden], rows)


def dead_sessions_summary(dead: list[UserSession]) -> str:
    """Summarize KV rows that died without deregistering, for the log.

    A session that shuts down cleanly deletes its own KV row, so a row
    :func:`~biff.wire.presence_liveness.dead_sessions` still finds stopped
    heartbeating without cleanup: killed, wedged, or its host vanished
    (DES-057). This is operator information for biff.log, never ``/who``
    output. Counts and idle durations only, no names. Returns ``""`` when
    *dead* is empty.
    """
    if not dead:
        return ""
    by_recency = sorted(dead, key=lambda s: s.last_active, reverse=True)
    ages = ", ".join(format_idle(s.last_active) for s in by_recency)
    noun = "session" if len(dead) == 1 else "sessions"
    return f"{len(dead)} {noun} stopped responding (last seen {ages})"


def log_dead_sessions(sessions: list[UserSession]) -> None:
    """Log, at INFO, the sessions among *sessions* that stopped responding.

    The one place /who (MCP tool and CLI) reports dead rows; they are never
    part of its output.
    """
    if summary := dead_sessions_summary(dead_sessions(sessions)):
        logger.info(summary)


# ---------------------------------------------------------------------------
# /finger — user status query
# ---------------------------------------------------------------------------


def _format_finger_idle(dt: datetime) -> str:
    """Format idle time matching BSD ``finger(1)`` style.

    Examples: ``0:03``, ``3:45``, ``1 day 7:22``
    """
    now = datetime.now(UTC)
    total_seconds = max(0, int((now - dt).total_seconds()))
    minutes = total_seconds // 60
    hours = minutes // 60
    days = hours // 24

    if days > 0:
        return f"{days} day{'s' if days > 1 else ''} {hours % 24}:{minutes % 60:02d}"
    return f"{hours}:{minutes % 60:02d}"


def format_user_header(session: UserSession) -> str:
    """Format the user-level header (shown once per user).

    ``UserSession.user``/``kind``/``display_name`` have no ``max_length``
    on the wire, and :func:`fmt_cell` pads its column to width but never
    truncates — an unbounded field would render one unbounded line instead
    of the intended fixed-width two-column layout. Each composed piece is
    clipped before padding.
    """
    login_label = SenderText.token(session.user)
    if session.kind:
        login_label = f"{login_label} [{SenderText.token(session.kind)}]"
    # each part is bounded already; clipping the whole would cut a closing quote
    left = f"Login: {login_label}"
    if visible_width(left) >= _LOGIN_COL_WIDTH:
        left += " "
    mesg = "on" if session.biff_enabled else "off"
    if session.display_name:
        name = SenderText.quoted(session.display_name)
        right = f"Name: {name}"
        line1 = f"▶  {fmt_cell(left, _LOGIN_COL_WIDTH, 'left')}{right}"
        line2 = f"   Messages: {mesg}"
        return f"{line1}\n{line2}"
    right = f"Messages: {mesg}"
    return f"▶  {fmt_cell(left, _LOGIN_COL_WIDTH, 'left')}{right}"


def _host_dir_lines(session: UserSession) -> list[str]:
    """Return the Host/Dir lines, one when they fit and two when they do not.

    A part is never wrapped: a wrap would split a quote across lines.
    """
    if not (session.hostname or session.pwd):
        return []
    host = SenderText.token(session.hostname) if session.hostname else "?"
    pwd = SenderText.path(session.pwd) if session.pwd else "?"
    both = f"Host: {host}  Dir: {pwd}"
    fits = visible_width(both) <= _ROW_TEXT_WIDTH
    parts = [both] if fits else [f"Host: {host}", f"Dir: {pwd}"]
    return [ROW_PREFIX + part for part in parts]


def _format_tty_block(session: UserSession) -> str:
    """Format per-TTY details (on-since, host/dir, plan).

    ``idle`` reads ``last_tool_at`` — the last real tool invocation —
    not ``last_active``, which the background heartbeat refreshes every
    tick regardless of activity and would otherwise make idle read as
    0-1 minutes for every live session.
    """
    idle = _format_finger_idle(session.last_tool_at)
    since = session.last_active.strftime("%a %b %d %H:%M (%Z)")
    tty_label = SenderText.token(
        session.tty_name or (session.tty[:8] if session.tty else "?")
    )

    lines = [f"   On since {since} on {tty_label}, idle {idle}"]
    if session.launched_by:
        launched = SenderText.token(session.launched_by)
        lines.append(f"   Launched by: {launched}")
    lines.extend(_host_dir_lines(session))
    plan = SenderText.quoted(session.plan, _PLAN_QUOTED_WIDTH) if session.plan else ""
    if plan:
        lines.append("   Plan:")
        chunks = wrap_cells(plan, _PLAN_TEXT_WIDTH, preserve_whitespace=True)
        lines.extend(_PLAN_INDENT + chunk for chunk in chunks)
    else:
        lines.append("   No Plan.")
    return "\n".join(lines)


def _format_role(entry: RoleEntry) -> str:
    """Render ``<role> (<team>) — reports to <role> (<person>)``, clipped."""
    text = f"{entry.role} ({entry.team})"
    if entry.manager_role:
        text += f" \N{EM DASH} reports to {entry.manager_role}"
        if entry.manager_person:
            text += f" ({entry.manager_person})"
    return _truncate(terminal_safe(text), _ROW_TEXT_WIDTH - 5)


def format_roles(roles: tuple[RoleEntry, ...]) -> str:
    """Render a ``/finger`` role section; ``""`` when *roles* is empty.

    One role is a ``Role:`` line; several are a ``Roles:`` block, one line
    per role.  Role data is repo-controlled text, so each line is
    neutralised and clipped like every other fixed-width cell.
    """
    if not roles:
        return ""
    if len(roles) == 1:
        return f"   Role: {_format_role(roles[0])}"
    lines = ["   Roles:", *(f"     {_format_role(r)}" for r in roles)]
    return "\n".join(lines)


def _join_blocks(*blocks: str) -> str:
    return "\n".join(b for b in blocks if b)


def format_finger(session: UserSession, roles: tuple[RoleEntry, ...] = ()) -> str:
    """Format a single session in BSD ``finger(1)`` style."""
    return _join_blocks(
        format_user_header(session), format_roles(roles), _format_tty_block(session)
    )


def format_finger_multi(
    sessions: list[UserSession], roles: tuple[RoleEntry, ...] = ()
) -> str:
    """Format all sessions for a user (header once, multiple tty blocks).

    Ordered most-recently-active first by ``last_tool_at``, matching the
    idle time each block renders (:func:`_format_tty_block`) — sorting on
    ``last_active`` instead would order by heartbeat recency, which is
    unrelated to the idle value shown.
    """
    by_idle = sorted(sessions, key=lambda s: s.last_tool_at, reverse=True)
    header = format_user_header(by_idle[0])
    tty_blocks = [_format_tty_block(s) for s in by_idle]
    return _join_blocks(header, format_roles(roles), "\n".join(tty_blocks))


# ---------------------------------------------------------------------------
# talk — conversation lines
# ---------------------------------------------------------------------------


def format_talk_line(label: str, body: str, *, stamp: str = "") -> list[str]:
    """Render one incoming talk line in the biff ``▶`` idiom, wrapped.

    Matches the ``who``/``read``/``wall`` convention: a leading ``▶``
    prefix, the sender's ``user:tty`` address, then the message — wrapped
    to :data:`TABLE_WIDTH` with continuation lines aligned under the body.
    *stamp* is the caller's ``[HH:MM] `` prefix (empty when timestamps are
    off).  All remote-controlled text is neutralised here via
    :func:`terminal_safe`, the output boundary.

    Returns one string per rendered line so the caller can colourise each, or
    an empty list when *body* is empty to begin with — a truly bodiless frame
    (an accept, or an invite sent with no opening line) has nothing to say and
    renders no line.  A body that is merely *invisible* after neutralisation
    (whitespace-only or control-only) is a different case: the sender did send
    something, so the recipient sees an explanatory line rather than silence —
    see :func:`visible_text`.

    The lead is bounded independently of the input: the label is truncated to
    :data:`_MAX_LABEL_WIDTH` and the continuation indent never exceeds
    :data:`TABLE_WIDTH`.  Without those caps a forged megabyte label would be
    copied onto every wrapped body chunk — O(label x body) allocation
    from a single frame (defense in depth behind the
    :meth:`TalkNotification.from_payload` boundary clamp).

    Precondition: *body* MUST already be boundary-clamped by the caller — the
    lead is capped here, but the body is not, so the wrap work is O(body).
    Every current caller passes the ≤ :data:`~biff.wire.talk_types.MAX_BODY_LEN`
    ``TalkNotification.nbody``; a future caller feeding an unclamped body from a
    non-notification source would reintroduce the linear term.
    """
    if not body:
        return []
    safe_body = visible_text(body)
    safe_label = _truncate(terminal_safe(label), _MAX_LABEL_WIDTH)
    lead = f"{HEADER_PREFIX}{stamp}{safe_label}  "
    width = max(_TALK_WRAP_MIN, TABLE_WIDTH - visible_width(lead))
    # preserve_whitespace=True keeps the sender's spacing *within* a line —
    # the default collapse would rewrite each whitespace char to a space.
    # terminal_safe has already stripped every control char (tabs, newlines)
    # before this point, so only spaces remain: nothing can inject a line or skew
    # the wrap width.  wrap_cells measures by terminal cell (wcwidth), not code
    # points, so CJK/emoji in the body wrap at the right boundary instead of
    # overflowing TABLE_WIDTH.  Whitespace that lands on a wrap boundary is
    # still dropped — the render is not byte-for-byte verbatim across wraps,
    # and deliberately so: keeping boundary spaces would skew continuation
    # lines off the hang indent for no reader benefit.
    chunks = wrap_cells(safe_body, width, preserve_whitespace=True) or [""]
    indent = " " * min(visible_width(lead), TABLE_WIDTH)
    return [lead + chunks[0], *(indent + chunk for chunk in chunks[1:])]


def format_talk_echo(prefix: str, message: str) -> str:
    """Render *prefix* followed by *message* wrapped to table width.

    Shares :func:`format_wall_confirmation`'s wrap treatment: the ``talk``
    accept/send confirmations and the ``/plan`` set confirmation both quote
    back the caller's own text — up to :data:`~biff.wire.talk_types.MAX_BODY_LEN`
    chars for talk, unbounded for a plan, potentially CJK/emoji-heavy — and
    must not embed it raw on one unbounded line.

    A non-empty *message* that has nothing visible to show — whitespace-only,
    or control/escape characters only — shows the same explicit fallback
    :func:`format_wall_confirmation` does, rather than a confirmation that
    looks successful but silently ate the caller's entire message.  See
    :func:`visible_text` for how the two cases are worded differently: a
    whitespace-only message was never actually stripped of anything, so it
    must not claim otherwise.  An empty *message* (e.g. clearing a plan) is
    left blank — that is the caller's deliberate intent, not a sanitization
    failure.
    """
    text = visible_text(message) if message else message
    chunks = wrap_cells(text, _ROW_TEXT_WIDTH, preserve_whitespace=True) or [""]
    body = "\n".join(ROW_PREFIX + chunk for chunk in chunks)
    return f"{prefix}\n{body}"


def format_talk_end(label: str) -> str:
    """Render a partner-hangup line in the ``▶`` idiom.

    The label is capped at :data:`_MAX_LABEL_WIDTH` like the
    :func:`format_talk_line` lead, so a forged sender label (bounded only by the
    :meth:`TalkNotification.from_payload` ingress clamp) cannot drive the hangup
    line past :data:`TABLE_WIDTH`.
    """
    # Two cells more than a bare label: a quoted one keeps both its quotes.
    safe_label = _truncate(terminal_safe(label), _MAX_LABEL_WIDTH + 2)
    return f"{HEADER_PREFIX}{safe_label} has ended the conversation."
