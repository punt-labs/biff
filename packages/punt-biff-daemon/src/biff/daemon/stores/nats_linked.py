"""The base of the relay mixins that reach the NATS connection through a link."""

from __future__ import annotations

from typing import TYPE_CHECKING

from biff.daemon.stores.nats_naming import NatsNaming

if TYPE_CHECKING:
    from biff.daemon.stores.nats_connection import NatsSupport
    from biff.daemon.stores.nats_health import ConnectionHealth
    from biff.daemon.stores.nats_link import NatsLink
    from biff.daemon.stores.nats_missing import MissingStore

__all__ = ["NatsLinked"]


class NatsLinked(NatsNaming):
    """What a mixin of a NATS relay reaches through the relay's connection.

    A mixin of the relay: the relay owns the link and sets the names the
    mixins read, declared below.
    """

    __slots__ = ()

    _link: NatsLink
    _health: ConnectionHealth
    _setup: NatsSupport
    _missing: MissingStore
    _stream_name: str
    _kv_bucket: str
    _wtmp_stream: str
    _names_bucket: str
