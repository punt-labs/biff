"""The calls that provision JetStream, typed the way biff makes them."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from nats.js.api import KeyValueConfig, StreamConfig
    from nats.js.kv import KeyValue

__all__ = ["JetStreamSetup"]


class JetStreamSetup(Protocol):
    """What provisioning asks of a JetStream context.

    The ``nats`` library leaves ``**params`` unannotated on these methods, so its
    own class reads as partly unknown to the type checker.  This is the exact
    shape biff calls, with every parameter and result typed.
    """

    async def create_key_value(self, *, config: KeyValueConfig) -> KeyValue:
        """Create the bucket *config* describes, or raise if it differs."""
        ...

    async def key_value(self, bucket: str) -> KeyValue:
        """Open the existing bucket *bucket*."""
        ...

    async def add_stream(self, *, config: StreamConfig) -> object:
        """Create the stream *config* describes, or raise if it differs."""
        ...

    async def stream_info(self, name: str) -> object:
        """Describe the stream *name*, or raise if there is none."""
        ...
