"""TTY session identity — generation, naming, and address parsing.

Each biff server instance gets a unique TTY identifier at startup,
analogous to a Unix PTY device name.  Combined with the username,
this forms a session key: ``{user}:{tty}``.
"""

from __future__ import annotations

import logging
import re
import secrets
import socket
from pathlib import Path
from typing import Protocol

logger = logging.getLogger(__name__)

_TTY_SEQ_RE = re.compile(r"^tty(\d+)$")
_TTY_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,20}$")
# Routing token: hex digits and hyphens, at least one hex digit (a bare
# "----" is not a valid id), max 64 chars (a UUID is 36).
_ROUTING_ID_RE = re.compile(r"^(?=.*[0-9a-fA-F])[0-9a-fA-F-]{1,64}$")

# Names-KV discriminator for session_id->tty reclaim hints.
# Reservation keys are {user}.{name}; the reclaim mapping is
# {user}.sid.{session_id}.  A reclaimed display name must never fall in this
# namespace, or it would collide with a hint key.
SID_HINT_NAMESPACE = "sid"


def validate_tty_name(name: str) -> str | None:
    """Validate a display tty name against the safe character allowlist.

    Returns ``None`` on success, or an error message string on failure.
    Display tty names (``ttyN`` and human-chosen aliases) may only
    contain ASCII alphanumeric characters, hyphens, and underscores
    (1-20 chars).  This prevents terminal escape injection when tty
    names are displayed in notifications and ``/read`` output.

    This is the *display alias* validator — kept tight for the names a
    human types and sees.  The routing token carried in the session key
    (a Claude ``session_id`` or hex fallback) is validated separately by
    :func:`validate_routing_id`, which admits the 36-char UUID shape.
    """
    if not _TTY_NAME_RE.fullmatch(name):
        return (
            f"Invalid tty name {name!r}: "
            "only letters, digits, hyphens, and underscores are allowed."
        )
    if name == SID_HINT_NAMESPACE:  # the resume hint could never record it
        return f"tty name {name!r} is reserved."
    return None


def validate_routing_id(routing_id: str) -> str | None:
    """Validate a routing token (the value half of the session key).

    Returns ``None`` on success, or an error message string on failure.
    The routing token is a Claude ``session_id`` (a hyphenated UUID) or
    the 8-char hex fallback from :func:`generate_tty`.  Both fit
    ``[0-9a-fA-F-]`` with no dots, so a single subject token stays
    NATS-safe.  The 64-char cap admits a UUID (36 chars) with headroom
    while still bounding the token.

    Distinct from :func:`validate_tty_name`: routing tokens may be long
    and hyphen-rich, display aliases must be short and escape-safe.
    """
    if not _ROUTING_ID_RE.fullmatch(routing_id):
        return (
            f"Invalid routing id {routing_id!r}: "
            "only hex digits and hyphens are allowed (max 64 chars)."
        )
    return None


def validate_reclaimable_name(name: str) -> str | None:
    """Validate a tty name read from the team-writable reclaim hint.

    Returns ``None`` when the name is safe to reserve, else an error message.
    The reclaim hint (the ``{user}.sid.{session_id}`` mapping value) is
    written by any team member, yet it flows into ``claim_tty_name`` and then
    into ``{user}.{name}`` KV keys and NATS subjects.  A poisoned value must
    not reach that path: it must pass the tight display-alias allowlist AND
    must not land in the reclaim-hint namespace (which would collide with a
    real hint key).
    """
    return validate_tty_name(name)  # no dots, and never the namespace itself


def generate_tty() -> str:
    """Generate an 8-character hex TTY identifier."""
    return secrets.token_hex(4)


def get_hostname() -> str:
    """Return the current hostname."""
    return socket.gethostname()


def get_pwd() -> str:
    """Return the current working directory."""
    return str(Path.cwd())


def build_session_key(user: str, tty: str) -> str:
    """Build a session key from user and tty: ``{user}:{tty}``."""
    return f"{user}:{tty}"


_HANDLE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
"""A user handle an address may carry: one token, with no space, quote or colon."""


def is_talk_address(user: str, tty: str = "") -> bool:
    """Return whether ``user[:tty]`` is an address the ``talk`` tool resolves.

    The user is a handle token; the tty, when there is one, is a display name or a
    routing id as :func:`validate_tty_name` and :func:`validate_routing_id` accept
    them.  Neither has room for free text, so an address that passes can be shown
    as something to run whoever chose its parts.
    """
    named = (
        not tty or validate_tty_name(tty) is None or validate_routing_id(tty) is None
    )
    return bool(_HANDLE_RE.fullmatch(user)) and named


def format_address(user: str, tty: str | None = None) -> str:
    """Render a canonical biff address: bare ``user:ttyN`` (or bare ``user``).

    The single source of truth for how an address is *shown*.  Biff dropped
    the ``@`` sigil: the canonical form carries no prefix.  The
    input parser (:func:`parse_address`) still tolerates one leading ``@``
    for muscle memory, but everything biff renders is bare.
    """
    return f"{user}:{tty}" if tty else user


def next_tty_name(existing_names: list[str]) -> str:
    """Return the lowest ``ttyN`` not already in use."""
    used: set[int] = set()
    for name in existing_names:
        m = _TTY_SEQ_RE.fullmatch(name)
        if m:
            used.add(int(m.group(1)))
    n = 1
    while n in used:
        n += 1
    return f"tty{n}"


_MAX_TTY_CLAIM_RETRIES = 5


class _TtyReservations(Protocol):
    """The tty-name reservation calls a session makes; a relay provides them."""

    async def reserve_tty_name(
        self, user: str, name: str, session_key: str
    ) -> bool: ...

    async def get_tty_reservation_owner(self, user: str, name: str) -> str | None: ...

    async def refresh_tty_reservation(
        self, user: str, name: str, session_key: str
    ) -> None: ...

    async def list_reserved_names(self, user: str) -> list[str]: ...

    async def release_tty_name(self, user: str, name: str) -> None: ...


async def claim_tty_name(
    relay: _TtyReservations,
    user: str,
    session_key: str,
    preferred: str | None = None,
) -> str:
    """Claim a globally unique TTY name via atomic reservation (DES-035).

    Uses ``relay.reserve_tty_name()`` which is backed by NATS KV
    ``create()`` — a server-side CAS operation that succeeds only if
    the key does not already exist.

    If *preferred* is given, attempts to reserve that exact name.  On
    collision, if the held reservation is already ours (same
    *session_key* — our own prior incarnation resuming before its
    reservation released), reclaim it in place; otherwise raise
    ``ValueError`` (the caller should show an error to the user).

    If *preferred* is ``None``, computes the lowest available ``ttyN``
    from existing reservations and retries on collision up to
    ``_MAX_TTY_CLAIM_RETRIES`` times.

    Returns the reserved name on success.  Raises ``RuntimeError``
    after exhausting retries (should never happen in practice).
    """
    if preferred is not None:
        candidate = preferred
        ok = await relay.reserve_tty_name(user, candidate, session_key)
        if ok:
            return candidate
        # Same-identity takeover: our own just-exited session may
        # still hold this alias in the exit->resume overlap — its reservation
        # has not released or TTL-expired yet.  Under identity routing the
        # reservation value is our session key ({user}:{session_id}, stable
        # across resume), so the held alias is already ours; reclaim it.
        # DES-035 uniqueness holds: only a reservation owned by THIS
        # session_key is taken over, never a different live session's.
        owner = await relay.get_tty_reservation_owner(user, candidate)
        if owner == session_key:
            # Guarantee we actually hold it before returning: refresh is a
            # no-op if the reservation vanished (release/TTL) between the
            # owner check and here (TOCTOU), so re-acquire atomically when it
            # is gone.  If another session grabbed it in the window the
            # atomic create fails and we fall through to the error.
            await relay.refresh_tty_reservation(user, candidate, session_key)
            if await relay.get_tty_reservation_owner(user, candidate) == session_key:
                return candidate
            if await relay.reserve_tty_name(user, candidate, session_key):
                return candidate
        msg = f"name {candidate!r} already in use"
        raise ValueError(msg)

    # Auto-assign: lowest ttyN not in the reserved set.
    existing = await relay.list_reserved_names(user)
    candidate = next_tty_name(existing)
    for attempt in range(_MAX_TTY_CLAIM_RETRIES):
        ok = await relay.reserve_tty_name(user, candidate, session_key)
        if ok:
            return candidate
        # Collision — re-enumerate and pick the next candidate.
        logger.debug(
            "TTY name %s collision (attempt %d), retrying",
            candidate,
            attempt + 1,
        )
        existing = await relay.list_reserved_names(user)
        candidate = next_tty_name(existing)

    msg = f"Failed to claim a TTY name after {_MAX_TTY_CLAIM_RETRIES} retries"
    raise RuntimeError(msg)


async def rename_tty(
    relay: _TtyReservations,
    user: str,
    session_key: str,
    old_name: str,
    preferred: str | None = None,
) -> str:
    """Claim a new name, then release *old_name* on success.

    Claim-then-release ordering ensures the old name is never lost.
    If the claim fails, the old name remains reserved.
    """
    # Re-establish reservation — it may have lapsed during extended
    # disconnection (e.g., laptop sleep exceeding KV TTL).
    # TTL refresh is handled by heartbeats during normal operation.
    if preferred and preferred == old_name:
        ok = await relay.reserve_tty_name(user, old_name, session_key)
        if not ok:
            # Key exists — verify we still own it before refreshing.
            owner = await relay.get_tty_reservation_owner(user, old_name)
            if owner != session_key:
                msg = f"name {old_name!r} already in use"
                raise ValueError(msg)
            await relay.refresh_tty_reservation(user, old_name, session_key)
        return old_name

    new_name = await claim_tty_name(relay, user, session_key, preferred=preferred)

    # New name claimed — now release old (best-effort).
    if old_name:
        try:
            await relay.release_tty_name(user, old_name)
        except Exception:  # noqa: BLE001
            logger.warning("Failed to release old TTY name %s", old_name)

    return new_name


def parse_address(address: str) -> tuple[str, str | None]:
    """Parse a ``user`` or ``user:tty`` address string.

    Returns ``(user, tty)`` where *tty* is ``None`` when not specified.
    The canonical form is bare; a single leading ``@`` is
    tolerated and stripped for muscle memory.  Exactly one ``@`` is
    removed — ``@@user`` keeps a literal ``@user`` so a malformed address
    is not silently normalized into a valid one.  Surrounding whitespace
    is stripped.
    """
    bare = address.strip().removeprefix("@")
    if ":" in bare:
        user, tty = bare.split(":", maxsplit=1)
        user = user.strip()
        tty = tty.strip()
        if not tty:
            msg = f"Empty TTY in address: {address!r}"
            raise ValueError(msg)
        return user, tty
    return bare, None
