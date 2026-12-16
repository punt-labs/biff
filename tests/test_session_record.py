"""Tests for one CLI session record: its states, its JSON form and its names."""

from __future__ import annotations

import dataclasses
import json
from datetime import UTC, datetime, timedelta, timezone

import pytest

from biff.wire.session_record import CliSessionRecord, SessionOwner
from tests.test_daemon.session_records import T0, new_record


class TestRecord:
    def test_new_is_live_with_cli_prefixed_id(self) -> None:
        rec = new_record()
        assert rec.state == "live"
        assert rec.session_id.startswith("cli-")
        assert len(rec.session_id) == len("cli-") + 16
        int(rec.session_id[4:], 16)
        assert rec.created_at == rec.last_attached_at == T0
        assert rec.ended_at is None

    def test_ids_are_never_equal(self) -> None:
        ids = {new_record().session_id for _ in range(50)}
        assert len(ids) == 50

    def test_frozen(self) -> None:
        rec = new_record()
        with pytest.raises(dataclasses.FrozenInstanceError):
            rec.tty = "tty2"  # type: ignore[misc]  # proving immutability

    def test_json_round_trip(self) -> None:
        rec = new_record()
        assert CliSessionRecord.from_json(rec.to_json()) == rec

    def test_naive_datetime_rejected(self) -> None:
        with pytest.raises(ValueError, match="timezone"):
            new_record(now=datetime(2026, 1, 1))

    def test_unknown_state_rejected_on_load(self) -> None:
        data = json.loads(new_record().to_json())
        data["state"] = "zombie"
        with pytest.raises(ValueError, match="state"):
            CliSessionRecord.from_json(json.dumps(data))


class TestStoredForm:
    def test_from_json_missing_key_is_value_error(self) -> None:
        data = json.loads(new_record().to_json())
        del data["tty"]
        with pytest.raises(ValueError, match="malformed"):
            CliSessionRecord.from_json(json.dumps(data))

    def test_from_json_bad_value_is_value_error(self) -> None:
        data = json.loads(new_record().to_json())
        data["created_at"] = "not-a-date"
        with pytest.raises(ValueError, match="malformed"):
            CliSessionRecord.from_json(json.dumps(data))

    def test_from_json_non_object_is_value_error(self) -> None:
        with pytest.raises(ValueError, match="malformed"):
            CliSessionRecord.from_json("[1, 2]")


def test_non_utc_now_round_trips() -> None:
    tz = timezone(timedelta(hours=5))
    rec = new_record(now=datetime(2026, 11, 14, 17, 0, tzinfo=tz))
    assert rec.created_at == T0
    assert rec.created_at.tzinfo is UTC
    assert CliSessionRecord.from_json(rec.to_json()) == rec


def test_every_generated_session_id_is_refused_as_a_session_name() -> None:
    """The id generator and the refusal of an id-shaped name share one pattern."""
    for _ in range(50):
        record = CliSessionRecord.new(
            tty="t",
            owner=SessionOwner(user="kai", repo="r", repo_root="/r", hostname="h"),
            now=T0,
        )
        with pytest.raises(ValueError, match="looks like a session id"):
            record.renamed(record.session_id)
