"""Value and enum types for the talk state machine (talk.tex schemas).

These are the pure, dependency-free data objects the ``TalkState`` machine
consumes and produces: the phase and accept-outcome enums, the typed
notification frame, a pending invite, and the agent-mode drain snapshot.
Isolating them here (PY-IC-9) lets front-ends and tests import the talk
vocabulary without pulling in the behavioural machinery or its relay
dependency.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import Enum, auto
from typing import TYPE_CHECKING, Self

from biff._formatting import terminal_safe
from biff.tty import format_address, is_talk_address

if TYPE_CHECKING:
    from collections.abc import Mapping

_CONTROL_TYPES = frozenset({"invite", "accept", "end", "withdraw"})
"""The session-scoped control frame types (talk.tex control notifications)."""

_KNOWN_TYPES = _CONTROL_TYPES | {"message"}
"""Every modeled talk frame type — a frame typed outside this set is a wake poke."""

_MISSING_SENDER = "?"
"""Placeholder for a sender whose ``from`` is missing or empty after neutralisation.

The reply address (:attr:`TalkNotification.sender_label`) must never render a
bare ``:tty`` — a control-only ``from`` collapses to this placeholder so the
user half is always present, matching :meth:`TalkNotification.from_payload`'s
default for a missing ``from``.
"""

MAX_BODY_LEN = 512
"""Message body length cap (talk.tex ``maxBodyLen``).

The single wire-boundary bound on a frame body.  ``TalkState._publish``
truncates outbound bodies here, but a custom or malicious publisher can post a
frame directly to the per-identity subject and bypass that path — every wire
field is attacker-controlled (DES-046) — so the *inbound* boundary
(:meth:`TalkNotification.from_payload`) must clamp too, before the frame is ever
enqueued or rendered.
"""

MAX_FIELD_LEN = 64
"""Length cap for identity wire fields (user, tty, frame type).

A user handle, a display tty name, and a frame type are all short by
construction; an inbound field longer than this is forged.  Clamping at the
boundary stops a megabyte ``from``/``from_tty`` from being stored in the queue
or amplified by the renderer — a giant sender label drives the per-line wrap
indent, turning one frame into O(label x body) output.
"""

MAX_KEY_LEN = MAX_FIELD_LEN * 2 + 1
"""Length cap for session-key wire fields (``user:tty``).

A real key is ``user:tty`` with each half bounded by :data:`MAX_FIELD_LEN`.
Routing compares keys for equality against our own bounded key, so a clamped
forged key still never matches — the clamp only bounds what a foreign frame can
allocate, never what it can reach.
"""


class TalkPhase(Enum):
    """The three phases of a talk session from one side's perspective."""

    IDLE = auto()  # tpIdle — normal mode, not in talk
    INVITING = auto()  # tpInviting — sent an invite, waiting for accept
    CONNECTED = auto()  # tpConnected — exchanging messages


@dataclass(frozen=True, slots=True)
class PendingInvite:
    """A pending talk invite awaiting a response (notification.tex ``talkPending``).

    Retains the inviter's session key so the accept hint names a specific
    session (``talk user:tty``, never a bare ``user`` that fails at the
    prompt), the inviter's display tty name (``ttyN``) so the hint reads as
    the same address ``/who`` shows and ``talk user:ttyN`` resolves against
    — not the opaque session-key hex — and the monotonic arrival time so the
    poller can age out an invite whose inviter never returns (notification.tex
    ``ExpirePendingInvite``).
    """

    user: str
    session_key: str
    tty: str
    arrived: float

    def __post_init__(self) -> None:
        """Enforce HintNamesSession: the key must name *this inviter's* session.

        A key missing either half — colonless (``user``), empty-tty (``user:``),
        or empty-user (``:tty``) — could only render a hint that fails at the
        prompt (``talk user`` or ``talk :tty``), so it is rejected at
        construction to keep every recorded invite's hint runnable
        (notification.tex ``HintNamesSession``).

        The key's user half must also equal ``user`` — the frame's ``from``.
        The accept path derives its target tty from ``session_key`` while the
        pending set is keyed by ``user``, so a frame whose ``from`` and
        ``from_key`` name different users (``user=A``, ``session_key=B:tty``)
        would let an accept addressed to ``A`` connect to ``B`` instead.  A
        mismatch is a forged or corrupt frame and is rejected here.

        This is the single validation gate — the wire boundary constructs
        through :meth:`from_notification` and inherits it.
        """
        key_user, sep, tty = self.session_key.partition(":")
        if not key_user or not sep or not tty:
            msg = f"session key must name a session (user:tty): {self.session_key!r}"
            raise ValueError(msg)
        if key_user != self.user:
            msg = (
                f"invite user {self.user!r} does not match session-key user "
                f"{key_user!r}"
            )
            raise ValueError(msg)

    @classmethod
    def from_notification(
        cls, notif: TalkNotification, *, arrived: float | None = None
    ) -> Self:
        """Build a pending invite from an invite frame, timing its arrival.

        The frame's session key is validated by ``__post_init__``; a malformed
        frame raises ``ValueError`` at this wire boundary rather than being
        recorded.

        *arrived* preserves the frame's original enqueue time when the invite
        is drained out of the bounded queue into ``talkPending``: without it the
        TTL window would restart at drain time and a stale invite could outlive
        ``PENDING_INVITE_TTL`` (up to ~2x).  Defaults to ``time.monotonic()``
        for the direct-record path where the frame is recorded on arrival.
        """
        return cls(
            # A sender whose name is not printable fails the key check below.
            user=terminal_safe(notif.nfrom),
            session_key=notif.nfrom_key,
            # The display tty is shown and echoed back in an accept; the sender
            # chose it, so only its printable characters are kept.
            tty=terminal_safe(notif.nfrom_tty),
            arrived=time.monotonic() if arrived is None else arrived,
        )

    @property
    def accept_command(self) -> str:
        """A runnable command that accepts this invite by naming the session.

        Prefers the inviter's display tty name (``talk user:ttyN``) — the
        form ``/who`` shows and ``SessionAddress.talk_target`` matches — so the
        printed hint is exactly what the recipient types.  Falls back to the
        session key when the frame carried no display tty (still a runnable
        ``talk user:tty`` by the ``HintNamesSession`` invariant).

        Built only from parts that fit the address grammar of the ``talk`` tool
        (:func:`biff.tty.is_talk_address`), never from the sender's text as sent:
        a name or tty that does not fit gives ``""``, and a caller prints no
        command.
        """
        tty = self.tty or self.session_key.partition(":")[2]
        if tty and is_talk_address(self.user, tty):
            return f"talk {format_address(self.user, tty)}"
        return ""


@dataclass(frozen=True, slots=True)
class TalkNotification:
    """A typed talk notification (talk.tex ``Notification`` schema)."""

    ntype: str
    nfrom: str
    nfrom_tty: str
    nfrom_key: str
    nto: str
    nbody: str

    @classmethod
    def from_payload(cls, raw: Mapping[str, object]) -> Self:
        """Build a notification from a raw NATS JSON payload.

        A missing or unrecognized ``type`` yields a wake-poke frame
        (:attr:`is_wake_poke`) — the shape a mail/wall notification takes when
        it rides the talk subject purely to wake the poller.  Such a frame is
        never enqueued or surfaced as a conversation line, so a ``/write`` mail
        body cannot appear as a phantom talk message.  The ``type`` is preserved
        verbatim (defaulting to the empty string) rather than coerced to
        ``message``, which would resurrect that phantom.

        Every string field is length-clamped here — the inbound wire boundary.
        A custom publisher can post any payload to the per-identity subject
        (DES-046), bypassing the sender-side ``MAX_BODY_LEN`` truncation, so a
        forged megabyte ``from``/``body`` would otherwise be enqueued whole and
        amplified O(label x body) by the renderer.  Clamping is length-only;
        :func:`terminal_safe` neutralises control characters at the render
        boundary.

        Each field is also *type*-guarded via :meth:`_trusted`: only a ``str`` is
        trusted, so a forged ``null`` (JSON None), number, or nested dict/list
        falls back to the field's documented default rather than leaking
        ``str(None)`` → ``"None"`` or stringifying a structure past the clamp.

        Session keys clamp *each half* of ``user:tty`` to :data:`MAX_FIELD_LEN`
        via :meth:`_key_field`, so a key's user-half is bounded identically to
        ``nfrom`` — clamping the whole key to :data:`MAX_KEY_LEN` while ``nfrom``
        clamped to :data:`MAX_FIELD_LEN` left a 65-char handle mismatched, and
        :meth:`PendingInvite.__post_init__` then silently dropped the invite.
        """
        return cls(
            ntype=cls._field(raw, "type", "", MAX_FIELD_LEN),
            nfrom=cls._field(raw, "from", _MISSING_SENDER, MAX_FIELD_LEN),
            nfrom_tty=cls._field(raw, "from_tty", "", MAX_FIELD_LEN),
            nfrom_key=cls._key_field(raw, "from_key"),
            nto=cls._key_field(raw, "to_key"),
            nbody=cls._field(raw, "body", "", MAX_BODY_LEN),
        )

    @staticmethod
    def _trusted(raw: Mapping[str, object], key: str, default: str) -> str:
        """Return the raw ``str`` at *key*, or *default* when it is not a str.

        The attacker-controlled ingress (DES-046) can carry any JSON type for a
        field.  Trust only a ``str``; coerce every other type (None, number,
        dict, list) to *default*, so no forged value is stringified — neither a
        leaked ``"None"`` nor a giant nested structure amplified past a clamp.
        """
        value = raw.get(key)
        return value if isinstance(value, str) else default

    @classmethod
    def _field(
        cls, raw: Mapping[str, object], key: str, default: str, limit: int
    ) -> str:
        """Return the trusted ``str`` at *key* length-clamped to *limit*."""
        return cls._trusted(raw, key, default)[:limit]

    @classmethod
    def _key_field(cls, raw: Mapping[str, object], key: str) -> str:
        """Return a ``user:tty`` session key with each half clamped identically.

        Bounds the user-half and tty-half to :data:`MAX_FIELD_LEN` each — the
        same bound ``nfrom``/``nfrom_tty`` use — so a self-consistent frame keeps
        ``key_user == nfrom`` after coercion.  A colonless (malformed) key stays
        colonless and is rejected downstream by
        :meth:`PendingInvite.__post_init__` — fail-closed.
        """
        user, sep, tty = cls._trusted(raw, key, "").partition(":")
        if not sep:
            return user[:MAX_FIELD_LEN]
        return f"{user[:MAX_FIELD_LEN]}:{tty[:MAX_FIELD_LEN]}"

    @property
    def sender_label(self) -> str:
        """Render the sender as a copy-pasteable ``user:tty`` reply address.

        Neutralises both halves via :func:`terminal_safe`, then strips them:
        spaces survive neutralisation, so a half that is empty OR whitespace-only
        is treated as absent.  An absent tty collapses to the bare ``user`` (never
        a dangling ``user:`` or ``user:   ``); an absent ``from`` falls back to
        :data:`_MISSING_SENDER` so the user half is never empty or all-space — the
        address must not begin with a bare ``:tty``.
        """
        user = terminal_safe(self.nfrom).strip() or _MISSING_SENDER
        tty = terminal_safe(self.nfrom_tty).strip()
        return f"{user}:{tty}" if tty else user

    @property
    def is_invite(self) -> bool:
        """Whether this is an ``invite`` control frame."""
        return self.ntype == "invite"

    @property
    def is_accept(self) -> bool:
        """Whether this is an ``accept`` control frame."""
        return self.ntype == "accept"

    @property
    def is_end(self) -> bool:
        """Whether this is an ``end`` control frame."""
        return self.ntype == "end"

    @property
    def is_withdraw(self) -> bool:
        """Whether this is a ``withdraw`` control frame (ntWithdraw)."""
        return self.ntype == "withdraw"

    @property
    def is_control(self) -> bool:
        """Whether this is a session-scoped control frame.

        Control frames (invite, accept, end, withdraw) carry a target session
        key in production and must name our session to apply.  A typeless
        broadcast message poke (write/wall mail notification) is not control
        and legitimately carries no target key.
        """
        return self.ntype in _CONTROL_TYPES

    @property
    def is_wake_poke(self) -> bool:
        """Whether this frame is a bare wake poke, not a modeled talk frame.

        A ``/write`` or ``/wall`` mail notification rides the talk subject with
        no ``type`` purely to wake the poller; a frame whose ``type`` is missing
        or unrecognized is such a poke.  It wakes the poller so the next tick
        re-checks, but is never enqueued or surfaced as a conversation line —
        otherwise a mail body would appear as a phantom talk message.
        """
        return self.ntype not in _KNOWN_TYPES


@dataclass(frozen=True, slots=True)
class QueuedNotification:
    """A queued notification paired with its monotonic arrival time.

    The arrival time is the time-to-live anchor for an *undrained* invite: on
    the MCP path an invite sits in the bounded queue until ``talk_read`` drains
    it into ``talkPending``, so without an enqueue-time stamp a never-drained
    invite (a crashed inviter that never sends ``ntWithdraw``, an idle-but-alive
    agent) would strand the ``[TALK]`` marker forever.  Stamping at enqueue lets
    the poller reap an aged invite still sitting in the queue — the same
    backstop ``notification.tex`` ``ExpirePendingInvite`` gives the invite it
    models as pending-on-arrival.
    """

    notif: TalkNotification
    arrived: float

    def withdrawn_by(self, inviter: str, withdraw_key: str) -> bool:
        """Whether a withdrawal from *inviter*'s *withdraw_key* cancels this frame."""
        notif = self.notif
        return (
            notif.is_invite
            and notif.nfrom == inviter
            and notif.nfrom_key == withdraw_key
        )


@dataclass(frozen=True, slots=True)
class AgentDrain:
    """Result of a drain of the whole talk queue, as biffd and the MCP read it.

    A read is not modal: it drains the whole queue in one pass.  Invites are
    recorded, an accept from the invited session connects us, messages are
    surfaced, and an end resets to idle.
    The connect and reset happen as side effects on the ``TalkState`` during
    the pass; this snapshot carries only what the front-end renders — the
    pending invites and the surfaced messages.

    ``auto_accept`` names the invite that triggered a higher-key mutual-glare
    auto-accept during the pass (talk.tex ``MutualAutoAccept``), or is ``None``
    when no auto-accept occurred.  The caller must publish an ``accept`` frame to
    that invite's origin: the lower-key partner connects ONLY on receiving it
    (there is no symmetric fallback), so without this side effect the partner
    strands.  ``None`` is the contract for "no glare completed", not a failure.
    """

    messages: tuple[TalkNotification, ...]
    pending: Mapping[str, PendingInvite]
    # None is the documented "no mutual-glare auto-accept happened" contract.
    auto_accept: TalkNotification | None = None

    @property
    def hung_up(self) -> bool:
        """Whether the pass took the connected partner's hangup and reset the talk."""
        return any(notif.is_end for notif in self.messages)
