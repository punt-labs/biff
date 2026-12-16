"""Tests for ``biff.daemon.operations.harness_record_port``."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime
from pathlib import Path

from biff.daemon.operations.harness_record_port import HarnessRecordStore, KeptSession
from biff.daemon.stores.harness_records import HarnessRecords
from biff.wire.frame_client import Hello


def _kept() -> KeptSession:
    hello = Hello(
        mac="0" * 64,
        client="mcp",
        session_id="s1",
        main_agent_id="",
        cwd="/w",
        user="kai",
    )
    return KeptSession(
        hello=hello,
        dormant_since=datetime(2026, 1, 1, tzinfo=UTC),
        failed_starts=0,
        relay_seed="seed",
    )


class TestKeptSession:
    def test_a_kept_session_is_replaced_not_changed(self) -> None:
        kept = _kept()
        counted = dataclasses.replace(kept, failed_starts=1)
        assert (kept.failed_starts, counted.failed_starts) == (0, 1)

    def test_a_kept_session_carries_what_the_daemon_knew(self) -> None:
        kept = _kept()
        assert kept.hello.session_id == "s1"
        assert kept.failed_starts == 0
        assert kept.relay_seed == "seed"


class TestHarnessRecordStore:
    def test_the_disk_records_are_a_store(self, tmp_path: Path) -> None:
        store: HarnessRecordStore = HarnessRecords(tmp_path)
        assert store.load() == ()
