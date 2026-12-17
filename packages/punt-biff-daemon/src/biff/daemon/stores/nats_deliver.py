"""Delivery of a message over NATS, and the best-effort wake pokes that follow it."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING

from biff.daemon.stores.channel_check_pending import CheckRefusal, PendingCheck
from biff.daemon.stores.channel_check_wire import CheckWire
from biff.daemon.stores.nats_linked import NatsLinked

if TYPE_CHECKING:
    from biff.wire.models import Message

__all__ = ["NatsDeliver"]

# The log lines carry the relay's name, which operators and tests filter on.
logger = logging.getLogger("biff.nats_relay")


class NatsDeliver(NatsLinked):
    """Publish a message to its JetStream subject and wake the recipient.

    A mixin of the relay: it needs the relay's connection and subject names.
    The JetStream publish is the critical path; the core-NATS pokes after it
    are best effort and never fail a delivery.
    """

    __slots__ = ()

    @staticmethod
    def _validated_sender_key(sender_key: str, from_user: str) -> str:
        """Return *sender_key* if well-formed and consistent, else ``""``."""
        user, _, tty = sender_key.partition(":")
        return sender_key if user and tty and user == from_user else ""

    async def request_channel_check(self, session_key: str) -> PendingCheck:
        """Ask the session *session_key* to prove its channel events arrive.

        Returns the wait for its acknowledgement; the caller closes it.  This is
        what ``biff doctor`` calls: it sends the request and waits up to 30
        seconds with :meth:`PendingCheck.confirmed`.
        """
        subject = self.channel_check_subject(session_key)
        return await PendingCheck.start(await self._link.get_nc(), subject, session_key)

    async def publish_channel_check_ack(
        self, reply: str, session_key: str, token: str
    ) -> None:
        """Tell the doctor listening on *reply* that *session_key* saw the check."""
        wire = CheckWire(await self._link.live_nc_or_reconnect())
        await wire.acknowledge(reply, session_key, token)

    async def publish_channel_check_refusal(self, reply: str, reason: str) -> None:
        """Tell the doctor listening on *reply* why its request was refused."""
        wire = CheckWire(await self._link.live_nc_or_reconnect())
        await wire.refuse(reply, CheckRefusal(reason).to_payload())

    async def deliver(
        self,
        message: Message,
        *,
        sender_key: str = "",
        target_repo: str | None = None,
    ) -> None:
        """Publish a message to the recipient's JetStream subject.

        If ``to_user`` contains a ``:`` (targeted), publish to the
        TTY subject.  Otherwise (broadcast), publish to the user
        subject — no session lookup, persists offline.

        When *target_repo* is set, the message is published to that
        repo's subject hierarchy (cross-repo delivery, DES-030).

        After JetStream delivery, publishes a lightweight notification
        on a core NATS subject so any active ``talk_listen`` call wakes
        immediately.  The notification is best-effort — delivery succeeds
        even if notification fails.

        ``sender_key`` is the sender's session key (``user:tty``) so
        the notification payload can identify the originating session.
        Receivers use this to reject self-echo (same user, different tty).
        If ``sender_key`` fails validation (bad format, user mismatch),
        it is silently dropped rather than propagated.

        Publishes with ``Nats-Msg-Id`` set to ``message.id``, so JetStream's
        server-side deduplication catches a redelivery of the SAME message
        (a caller retrying after an ack timeout) within the
        stream's duplicate window — a publish that actually landed on the
        server but whose ack was lost does not create a second copy.  This
        only dedupes when the caller reuses the same ``Message`` instance
        (and therefore the same ``id``) across a retry; a freshly
        constructed ``Message`` for what is logically the same send will
        not be recognized as a duplicate.
        """
        self._validate_user(message.from_user)
        sender_key = self._validated_sender_key(sender_key, message.from_user)
        js, _ = await self._link.ensure_connected()
        headers = {"Nats-Msg-Id": str(message.id)}

        if ":" in message.to_user:
            # Targeted delivery — TTY subject
            subject = self._subject_for_key(message.to_user, target_repo=target_repo)
            await self._link.tracked(
                "publish",
                js.publish(
                    subject, message.model_dump_json().encode(), headers=headers
                ),
            )
        else:
            # Broadcast — single user subject, no session lookup
            self._validate_user(message.to_user)
            repo = self._validate_repo(target_repo) if target_repo else self._repo_name
            if target_repo:
                subject = f"{self._stream_prefix}.{repo}.inbox.{message.to_user}"
            else:
                subject = self._user_subject(message.to_user)
            await self._link.tracked(
                "publish",
                js.publish(
                    subject, message.model_dump_json().encode(), headers=headers
                ),
            )
            # Wake poke (DES-062): broadcast delivery has no session identity
            # to target, so it cannot ride talk_notify_subject — a second
            # always-on SUB per repo+user listens on the repo-scoped inbox
            # subject instead. Best-effort; never fails delivery (the
            # JetStream publish above already succeeded), and identical in
            # shape to the pre-existing targeted-message poke below — but
            # "never blocks" overstates it: both pokes resolve their client
            # via live_nc_or_reconnect, whose reconnect fall-through is
            # bounded by _NOTIFY_RECONNECT_TIMEOUT (3s), not zero, when the
            # cached client is gone. Moving either poke onto a background
            # task would make the "never blocks" claim literally true, but
            # background-task scheduling is a presentation-layer concern —
            # this is core/relay code, which must not import presentation
            # modules. The bound stays inline, deliberately.
            await self._publish_inbox_notification(repo, message.to_user)

        # Notify any active talk_listen subscriber (core NATS, fire-and-forget).
        await self._publish_talk_notification(message.to_user, message, sender_key)

    async def _publish_talk_notification(
        self,
        to_user: str,
        message: Message | None = None,
        sender_key: str = "",
    ) -> None:
        """Publish a talk notification so ``talk_listen`` wakes up.

        The payload carries the sender, message body, and sender session
        key so biffd's ``TalkFeed`` can show incoming talk messages
        and reject self-echo.  Falls back to ``b"1"`` if no message.

        The subject is ``subjectOf`` of the targeted recipient identity
        (talk.tex): only a ``user:tty`` recipient names a single session to
        wake.  A bare-user broadcast has no session identity, so no
        instant-wake frame is published on this subject (see
        :meth:`_publish_inbox_notification` for that case).

        Best-effort: failures are logged at debug level and never
        propagate — the JetStream delivery (the critical path) has
        already succeeded.  Resolves the client via
        :meth:`NatsLink.live_nc_or_reconnect` rather than reading the link's
        cached client directly, so a poke issued right after a client rebuild (the
        cached client discarded, not yet re-dialed) reconnects and still
        publishes instead of silently no-opping on the stale reference.
        """
        if ":" not in to_user:
            return
        try:
            nc = await self._link.live_nc_or_reconnect()
            if message is not None:
                data: dict[str, str] = {
                    "from": message.from_user,
                    "body": message.body,
                    "to_key": to_user,
                }
                if sender_key:
                    data["from_key"] = sender_key
                if message.from_tty:
                    data["from_tty"] = message.from_tty
                payload = json.dumps(data).encode()
            else:
                payload = b"1"
            await nc.publish(self.talk_notify_subject(to_user), payload)
        except Exception:
            logger.debug("Talk notification failed", exc_info=True)

    async def _publish_inbox_notification(self, repo: str, user: str) -> None:
        """Publish a payload-less wake poke for a broadcast message (DES-062).

        Mirrors :meth:`_publish_talk_notification`'s error discipline
        exactly: resolve the client via :meth:`NatsLink.live_nc_or_reconnect` and never
        propagate a failure, since
        the JetStream delivery in :meth:`deliver` — the critical path —
        has already succeeded by the time this runs.  The poke carries no
        payload; the subscriber (the daemon's ``PushFeed``, which listens on
        :meth:`inbox_notify_subject`) only wakes the push loop, which
        recomputes the unread count on its own next pass.
        """
        await self._setup.poke(
            self._link.live_nc_or_reconnect,
            lambda: self.inbox_notify_subject(repo, user),
            f"Inbox wake poke in {repo}",
        )
