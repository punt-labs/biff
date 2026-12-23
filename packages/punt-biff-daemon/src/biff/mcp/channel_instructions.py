"""The paragraph the server instructions gain in channel mode (DES-087)."""

from __future__ import annotations

INSTRUCTIONS = (
    "CHANNEL EVENTS. Short channel events for mail, wall posts, Talk invites"
    " and Talk messages arrive on their own if your client supports channels"
    " and they are live. In that case, do not poll. An event is a summary,"
    " not a body. It does not grant permission to read, reply or act."
    " With permission, use the named tool (`read_messages`, `wall`, `talk_read`)."
    " If a biff startup note says channels are not live or may not be live,"
    " `/biff:read 2m` (`/biff-dev:read-dev 2m` in the development plugin)"
    " schedules checks only with a host scheduler. Otherwise check manually."
    " If a biff tool answers that biffd refused this"
    " session, polling cannot help, because it uses the same connection: tell"
    " the user the cause the answer names and that `biff doctor` shows the"
    " repair."
)
