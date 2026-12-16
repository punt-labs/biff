"""The stamp reader port is satisfied by the hook's stamp file."""

from __future__ import annotations

from typing import TYPE_CHECKING

from biff.daemon.stores.activity_stamp import ActivityStamp

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

    from biff.daemon.operations.stamp_reader import StampReader


def test_the_hook_stamp_file_is_a_stamp_reader_that_has_never_been_stamped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    reader: StampReader = ActivityStamp("s-port")

    assert reader.touched_at() is None
