"""What a relay mixin reaches through the relay's link, and what it never holds."""

from __future__ import annotations

from biff.daemon.stores.nats_deliver import NatsDeliver
from biff.daemon.stores.nats_linked import NatsLinked
from biff.nats_relay import NatsRelay


def test_a_mixin_holds_no_instance_data() -> None:
    assert NatsLinked.__slots__ == ()


def test_every_concern_of_the_relay_builds_on_it() -> None:
    assert issubclass(NatsDeliver, NatsLinked)


def test_the_relay_keeps_its_connection_state_in_its_link() -> None:
    relay = NatsRelay(url="tls://fake:4222", repo_name="test")
    assert "_nc" not in vars(relay)
    assert "_nc" in vars(relay._link)
