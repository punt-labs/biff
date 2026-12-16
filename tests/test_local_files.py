"""The directory of a local relay: its names are checked before they make a path."""

from __future__ import annotations

from pathlib import Path

import pytest

from biff.daemon.stores.local_files import LocalFiles
from biff.relay import LocalRelay


@pytest.fixture
def relay(tmp_path: Path) -> LocalRelay:
    return LocalRelay(data_dir=tmp_path)


def test_the_directory_is_the_one_given(relay: LocalRelay, tmp_path: Path) -> None:
    assert relay.data_dir == tmp_path


@pytest.mark.parametrize("user", ["", "a/b", "a\\b", "a..b"])
def test_a_user_that_could_escape_the_directory_is_refused(user: str) -> None:
    with pytest.raises(ValueError, match="Invalid username"):
        LocalFiles._validate_user(user)


@pytest.mark.parametrize("key", ["kai", "kai:", "kai:a/b", "kai:a:b", "kai:.."])
def test_a_session_key_that_could_escape_is_refused(
    relay: LocalRelay, key: str
) -> None:
    with pytest.raises(ValueError, match="Invalid"):
        relay._validate_session_key(key)


def test_a_session_inbox_path_flattens_the_key(
    relay: LocalRelay, tmp_path: Path
) -> None:
    assert relay._inbox_path_for_key("kai:ab12") == tmp_path / "inbox-kai-ab12.jsonl"


def test_a_user_inbox_path_cannot_collide_with_a_session_inbox(
    relay: LocalRelay, tmp_path: Path
) -> None:
    assert relay._user_inbox_path("kai") == tmp_path / "userinbox-kai.jsonl"


def test_a_missing_file_has_no_lines(tmp_path: Path) -> None:
    assert LocalFiles._lines(tmp_path / "nothing.jsonl") == []


def test_the_lock_file_is_created_in_the_directory(
    relay: LocalRelay, tmp_path: Path
) -> None:
    with relay._lock():
        assert (tmp_path / ".lock").exists()
