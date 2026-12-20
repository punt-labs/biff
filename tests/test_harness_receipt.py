"""Check native ownership evidence independently of the host commands."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from biff.cli.harness_receipt import HarnessReceipt


@pytest.fixture
def receipt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(tmp_path / "private-root"))
    return tmp_path / ".punt-labs/biff/plugins/pi.json"


def test_round_trip_and_remove(receipt: Path) -> None:
    selected = HarnessReceipt("pi")
    assert selected.owned() == ""
    selected.record("npm:@punt-labs/biff-pi@1.2.3")
    assert "private-root" not in receipt.read_text()
    assert HarnessReceipt("pi").owned() == "npm:@punt-labs/biff-pi@1.2.3"
    selected.record("")
    assert not receipt.exists()


def test_scope_changes(receipt: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    selected = HarnessReceipt("pi")
    selected.record("owned")
    original = receipt.read_bytes()
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(Path.home() / "elsewhere"))
    with pytest.raises(RuntimeError, match="configuration changed"):
        selected.check_scope()
    with pytest.raises(RuntimeError, match="invalid receipt"):
        HarnessReceipt("pi").owned()
    assert receipt.read_bytes() == original


@pytest.mark.parametrize(
    "invalid", ["private-data", json.dumps({"host": "pi", "target": "owned"})]
)
def test_invalid_receipt(receipt: Path, invalid: str) -> None:
    receipt.parent.mkdir(parents=True)
    receipt.write_text(invalid)
    with pytest.raises(RuntimeError, match="receipt") as exc:
        HarnessReceipt("pi").owned()
    assert "private-data" not in str(exc.value)


@pytest.mark.parametrize("location", ["file", "directory"])
def test_symlink_is_not_ownership(receipt: Path, location: str) -> None:
    selected = HarnessReceipt("pi")
    selected.record("owned")
    path = receipt if location == "file" else receipt.parent
    original = path.rename(path.with_name("original"))
    path.symlink_to(original)
    with pytest.raises(RuntimeError, match="Unsafe receipt"):
        selected.owned()
