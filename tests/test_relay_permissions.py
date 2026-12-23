"""The local relay's directories are 0700 and its files 0600."""

from __future__ import annotations

import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from biff.relay import LocalRelay
from biff.wire.models import Message, UserSession, WallPost


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@pytest.fixture
def relay_dir(tmp_path: Path) -> Path:
    return tmp_path / "repo" / ".punt-labs" / "local" / "biff" / "relay"


def _message(to_user: str) -> Message:
    return Message(from_user="kai", to_user=to_user, body="hi")


async def test_directories_are_created_0700(relay_dir: Path) -> None:
    await LocalRelay(relay_dir).deliver(_message("eric"))
    assert _mode(relay_dir) == 0o700
    assert _mode(relay_dir.parent) == 0o700


async def test_existing_directories_are_chmodded(relay_dir: Path) -> None:
    relay_dir.mkdir(parents=True)
    relay_dir.parent.chmod(0o755)
    relay_dir.chmod(0o755)
    await LocalRelay(relay_dir).deliver(_message("eric"))
    assert _mode(relay_dir) == 0o700
    assert _mode(relay_dir.parent) == 0o700


async def test_a_custom_data_dir_is_private_but_its_parent_is_left_alone(
    tmp_path: Path,
) -> None:
    parent = tmp_path / "shared"
    parent.mkdir()
    parent.chmod(0o755)
    await LocalRelay(parent / "mine").deliver(_message("eric"))
    assert _mode(parent / "mine") == 0o700
    assert _mode(parent) == 0o755


async def test_broadcast_and_targeted_messages_are_0600(relay_dir: Path) -> None:
    relay = LocalRelay(relay_dir)
    await relay.deliver(_message("eric"))
    await relay.deliver(_message("eric:tty1"))
    assert _mode(relay_dir / "userinbox-eric.jsonl") == 0o600
    assert _mode(relay_dir / "inbox-eric-tty1.jsonl") == 0o600


async def test_rewritten_inbox_stays_0600(relay_dir: Path) -> None:
    relay = LocalRelay(relay_dir)
    message = _message("eric:tty1")
    await relay.deliver(message)
    await relay.mark_read("eric:tty1", [message.id])
    assert _mode(relay_dir / "inbox-eric-tty1.jsonl") == 0o600


async def test_existing_loose_file_is_tightened_on_next_write(
    relay_dir: Path,
) -> None:
    relay_dir.mkdir(parents=True)
    inbox = relay_dir / "userinbox-eric.jsonl"
    inbox.write_text("")
    inbox.chmod(0o644)
    await LocalRelay(relay_dir).deliver(_message("eric"))
    assert _mode(inbox) == 0o600


async def test_session_and_wall_files_are_0600(relay_dir: Path) -> None:
    relay = LocalRelay(relay_dir)
    await relay.update_session(UserSession(user="kai", tty="abc12345"))
    await relay.set_wall(
        WallPost(
            text="deploy",
            from_user="kai",
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
    )
    assert _mode(relay_dir / "sessions.json") == 0o600
    assert _mode(relay_dir / "wall.json") == 0o600


async def test_unreadable_wall_does_not_block_arrivals(relay_dir: Path) -> None:
    relay = LocalRelay(relay_dir)
    (relay_dir / "wall.json").mkdir(parents=True)
    assert await relay.wall_snapshot() == (None, 0)
    assert await relay.get_wall() is None
    assert (relay_dir / "wall.json").is_dir()


async def test_wall_clear_and_expiry_keep_only_the_revision(relay_dir: Path) -> None:
    relay = LocalRelay(relay_dir)
    now = datetime.now(UTC)
    post = WallPost(
        text="private", from_user="kai", expires_at=now + timedelta(hours=1)
    )
    await relay.set_wall(post)
    assert await relay.wall_snapshot() == (post, 1)
    await relay.set_wall(None)
    assert await relay.wall_snapshot() == (None, 2)
    await relay.set_wall(post.model_copy(update={"expires_at": now}))
    assert await relay.wall_snapshot() == (None, 3)
    assert "private" not in (relay_dir / "wall.json").read_text()
    assert _mode(relay_dir / "wall.json") == 0o600
    await LocalRelay(relay_dir).set_wall(post)
    assert await relay.wall_snapshot() == (post, 4)


async def test_tty_reservation_file_is_0600(relay_dir: Path) -> None:
    relay = LocalRelay(relay_dir)
    assert await relay.reserve_tty_name("kai", "tty1", "kai:abc12345")
    assert _mode(relay_dir / "ttyname-kai-tty1.lock") == 0o600
