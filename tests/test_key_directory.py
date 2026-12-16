"""The nostr directory answers the port `biff key` is written against."""

from __future__ import annotations

from pathlib import Path

from biff.commands.key_directory import KeyDirectory
from biff.wire.nostr_directory import NostrDirectory


def test_the_nostr_directory_is_a_key_directory(tmp_path: Path) -> None:
    directory: KeyDirectory = NostrDirectory(None, tmp_path / "nostr.yaml")
    directory.publish("claude", {"npub": "npub1abc"})
    assert directory.npub("claude") == "npub1abc"
    assert directory.fields("claude") == {"npub": "npub1abc"}
    assert directory.npub("rmh") is None


def test_the_port_tells_a_handle_from_other_text(tmp_path: Path) -> None:
    directory: KeyDirectory = NostrDirectory(None, tmp_path / "nostr.yaml")
    assert directory.is_handle("claude")
    assert not directory.is_handle("Not A Handle")
