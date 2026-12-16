"""Tests for ``biff.wire.session_store_port``."""

from __future__ import annotations

from typing import TYPE_CHECKING

from biff.wire.session_pointer_port import SessionPointer
from biff.wire.session_store import CliSessionStore
from biff.wire.session_store_port import SessionStore
from tests.test_daemon.session_records import new_record

if TYPE_CHECKING:
    from pathlib import Path


def _asked_of(protocol: type) -> set[str]:
    return {
        name
        for name, value in vars(protocol).items()
        if not name.startswith("_") and (callable(value) or isinstance(value, property))
    }


def _ids_through_the_port(store: SessionStore) -> list[str]:
    """Read the store the way the session verbs do: only through the protocol."""
    return [record.session_id for record in store.list()]


class TestSessionStorePort:
    def test_the_filesystem_store_defines_everything_the_port_asks_for(self) -> None:
        assert _asked_of(SessionStore) - set(dir(CliSessionStore)) == set()

    def test_the_port_asks_for_what_the_session_verbs_call(self) -> None:
        assert _asked_of(SessionStore) == {
            "root",
            "current_pointer",
            "create",
            "read",
            "list",
            "attach",
            "rename",
            "lapse",
            "end",
            "expire",
            "expire_plan_markers",
            "lifecycle",
        }

    def test_a_store_read_through_the_port_returns_what_was_created(
        self, tmp_path: Path
    ) -> None:
        store = CliSessionStore(tmp_path / "sessions")
        record = new_record()
        store.create(record)
        assert _ids_through_the_port(store) == [record.session_id]

    def test_the_pointer_beside_the_records_reads_a_repo_pointer_through_the_port(
        self, tmp_path: Path
    ) -> None:
        store = CliSessionStore(tmp_path / "sessions")
        repo = tmp_path / "repo"
        repo.mkdir()
        pointer: SessionPointer = store.current_pointer()
        assert pointer.read(repo) is None
        store.current_pointer().write(repo, "cli-0123456789abcdef")
        assert pointer.read(repo) == "cli-0123456789abcdef"
        assert store.current_pointer().root == tmp_path / "current"
