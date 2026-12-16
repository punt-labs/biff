"""The provisioning calls biff types are the ones the nats library offers."""

from __future__ import annotations

import inspect

import pytest
from nats.js.client import JetStreamContext

from biff.daemon.stores.nats_jetstream_setup import JetStreamSetup


@pytest.mark.parametrize(
    "name", ["create_key_value", "key_value", "add_stream", "stream_info"]
)
def test_the_real_context_offers_each_call_the_setup_names(name: str) -> None:
    assert inspect.iscoroutinefunction(getattr(JetStreamContext, name))
    assert inspect.iscoroutinefunction(getattr(JetStreamSetup, name))
