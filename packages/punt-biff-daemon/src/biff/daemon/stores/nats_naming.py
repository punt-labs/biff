"""Subject, key and durable names of a NATS relay, and the checks that guard them."""

from __future__ import annotations

__all__ = ["NatsNaming"]


class NatsNaming:
    """The names a NATS relay gives its subjects, keys and consumers.

    A mixin of the relay: it reads the stream prefix, the repo name and the
    subject prefix the relay sets, declared below.  Every name is checked for
    characters that would escape its NATS token before it is built.
    """

    __slots__ = ()

    _repo_name: str
    _stream_prefix: str
    _subject_prefix: str

    @staticmethod
    def _subject_safe(value: str, what: str) -> str:
        """Return *value* unless it is empty or holds a NATS subject metacharacter."""
        if not value or any(c in value for c in (".", "*", ">", " ", ":")):
            msg = f"Invalid {what}: {value!r}"
            raise ValueError(msg)
        return value

    @staticmethod
    def _validate_user(user: str) -> str:
        """Reject usernames that could escape NATS subject boundaries.

        NATS subjects use ``.`` as a separator and ``*``/``>`` as
        wildcards.  Allowing these in usernames would let a crafted
        name match unintended subjects. ``:`` is rejected too — it is
        the separator :meth:`talk_notify_subject` uses to render its
        ``user:tty`` fourth token, and :meth:`inbox_notify_subject`'s
        disjointness from it depends on a bare user never containing one.
        """
        return NatsNaming._subject_safe(user, "username")

    @staticmethod
    def _validate_tty(tty: str) -> str:
        """Reject TTY values that would break NATS subjects or KV keys."""
        return NatsNaming._subject_safe(tty, "tty")

    @staticmethod
    def _validate_repo(repo: str) -> str:
        """Reject repo names that could escape NATS subject boundaries.

        ``:`` is not a NATS subject token separator, so no escape is
        demonstrated for it here the way it is for ``_validate_user``'s
        disjointness from ``talk_notify_subject``'s ``user:tty`` shape --
        this is a defense-in-depth alignment with that rejected set, so
        a future subject that does key on repo names the same way is not
        the one place the family's rejected-character sets disagree.
        """
        return NatsNaming._subject_safe(repo, "repo name")

    def _subject_for_key(
        self, session_key: str, *, target_repo: str | None = None
    ) -> str:
        """NATS subject for a session key: ``biff.{repo}.inbox.{user}.{tty}``."""
        user, tty = session_key.split(":", maxsplit=1)
        self._validate_user(user)
        self._validate_tty(tty)
        repo = self._validate_repo(target_repo) if target_repo else self._repo_name
        return f"{self._stream_prefix}.{repo}.inbox.{user}.{tty}"

    def _user_subject(self, user: str) -> str:
        """NATS subject for a user's broadcast inbox: ``biff.{repo}.inbox.{user}``.

        3 tokens (distinct from the 4-token TTY subject).
        """
        self._validate_user(user)
        return f"{self._subject_prefix}.{user}"

    def _user_durable_name(self, user: str) -> str:
        """Durable consumer name for a user's broadcast inbox.

        Repo-prefixed (DES-016) to avoid collisions in shared streams.
        Uses ``userinbox-`` suffix to avoid collision with TTY durable
        names (``{repo}-inbox-{user}-{tty}``).
        """
        return f"{self._repo_name}-userinbox-{user}"

    def _kv_key(self, session_key: str) -> str:
        """KV key for a session: ``{repo}.{user}.{tty}`` (DES-016)."""
        user, tty = session_key.split(":", maxsplit=1)
        self._validate_user(user)
        self._validate_tty(tty)
        return f"{self._repo_name}.{user}.{tty}"

    @staticmethod
    def wall_kv_key(repo_name: str) -> str:
        """KV key for the team wall: ``{repo}.wall`` (DES-016)."""
        return f"{repo_name}.wall"

    @property
    def _wall_kv_key(self) -> str:
        """Instance shorthand for :meth:`wall_kv_key`."""
        return self.wall_kv_key(self._repo_name)

    def talk_notify_subject(self, session_key: str) -> str:
        """NATS core subject for talk frames addressed to *session_key*.

        Keyed on the identity alone (talk.tex ``subjectOf~k = k``): the
        globally-unique ``user:tty`` identity is the whole subject, so a
        frame reaches the addressed ``user:tty`` whatever repository or
        organization either party runs in.  Neither repository nor
        organization is a routing coordinate — a reply routes to the peer's
        identity taken from the frame, held locally.  Visibility
        is the only gate, enforced at resolution, not on the subject.  A
        session subscribes to ``subjectOf`` of its own key; a sender
        publishes to ``subjectOf`` of the peer's key.  Core NATS (no
        stream) — frames are dropped if nobody is listening.
        """
        user, _, tty = session_key.partition(":")
        self._validate_user(user)
        self._validate_tty(tty)
        return f"{self._stream_prefix}.talk.notify.{user}:{tty}"

    def channel_check_subject(self, session_key: str) -> str:
        """NATS core subject for channel check requests to *session_key*.

        Like :meth:`talk_notify_subject` it is keyed on the globally unique
        ``user:tty`` identity alone, and its third token (``check``) keeps it
        out of the inbox stream's ``*.inbox.>`` filter.  Core NATS: a request to
        a session nobody is listening for is dropped, and the doctor's wait
        times out.
        """
        user, _, tty = session_key.partition(":")
        self._validate_user(user)
        self._validate_tty(tty)
        return f"{self._stream_prefix}.channel.check.{user}:{tty}"

    def inbox_notify_subject(self, repo: str, user: str) -> str:
        """NATS core subject for a broadcast-message wake poke to *user* in *repo*.

        Repo-scoped (DES-062), unlike :meth:`talk_notify_subject`'s
        identity-routed form: a broadcast poke names a bare ``user``, not a
        globally-unique ``user:tty`` identity, so it cannot be routed the
        same way.  It is scoped to the same repo as the durable subject it
        signals — the repo-partitioned broadcast inbox
        ``{stream_prefix}.{repo}.inbox.{user}`` (DES-013/DES-030) — waking
        only the sessions in that repo that can read that inbox.  A
        repo-less subject would wake every repo's sessions of *user* for an
        inbox most of them cannot see.

        Deliberately **not** ``{stream_prefix}.{repo}.inbox.notify.{user}``,
        the shape this originally shipped with: the durable inbox stream is
        provisioned with the wildcard filter
        ``{stream_prefix}.*.inbox.>`` (:meth:`NatsProvision.provision`), and that
        pattern matches *any* subject with ``inbox`` as its third token, poke
        subject included.  A poke published on such a subject is silently
        captured into the shared JetStream WORK_QUEUE stream — no
        consumer ever reads it, retention has no ``max_age``/``max_msgs``
        for this per-message case, so it sits there forever, permanently
        consuming a slot in the shared 100 MiB budget and, over enough
        broadcasts, evicting real undelivered messages.  Every poke
        subject must be checked against the stream's *filter*, not just
        compared as a literal string against other subjects: a subject can
        be entirely distinct from every other subject in use and still
        collide with a wildcard.  Putting ``notify`` where ``inbox`` was —
        matching :meth:`talk_notify_subject`'s own stream-safe shape — is
        what keeps this pattern from ever containing the ``inbox`` token
        the durable stream filters on.

        This also can never collide with a talk-notify subject, even for a
        repo literally named ``talk``: :meth:`talk_notify_subject`'s fourth
        token is always a session-scoped ``user:tty`` (containing ``:``),
        while this subject's fourth token is always a bare ``user`` (never
        containing ``:``, enforced by :meth:`_validate_user`) — the two
        shapes are disjoint by construction, not by naming convention.
        """
        self._validate_user(user)
        self._validate_repo(repo)
        return f"{self._stream_prefix}.{repo}.notify.{user}"

    def wall_notify_subject(self, repo: str) -> str:
        """NATS core subject for a wall-change wake poke in *repo*.

        Repo-scoped and **user-independent**, unlike
        :meth:`inbox_notify_subject`'s per-user form: a wall is a team
        broadcast, so a wall change must wake every session in the repo
        regardless of which user owns it.  A wall poke names only the repo
        (``{stream_prefix}.{repo}.wallnotify``); every session that can see
        the repo subscribes to the same subject.

        Stream-safe by the same discipline the inbox-notify subject
        documents: the durable inbox stream filters on
        ``{stream_prefix}.*.inbox.>`` and the wtmp stream on
        ``{stream_prefix}.*.wtmp.>``.  This subject's third token is
        ``wallnotify`` — neither ``inbox`` nor ``wtmp`` — so a poke
        published here is never captured into either JetStream WORK_QUEUE
        and left to rot in the shared budget.  It is a bare core-NATS
        pub/sub subject with no JetStream retention at all.
        """
        self._validate_repo(repo)
        return f"{self._stream_prefix}.{repo}.wallnotify"

    def _durable_name(self, session_key: str) -> str:
        """Durable consumer name for a session's inbox.

        Repo-prefixed (DES-016) to avoid collisions in shared streams.
        WORK_QUEUE streams allow only one consumer per filter subject.
        Using a durable consumer lets repeated calls reuse the same
        server-side consumer instead of racing with ephemeral cleanup.
        """
        return f"{self._repo_name}-inbox-{session_key.replace(':', '-')}"
