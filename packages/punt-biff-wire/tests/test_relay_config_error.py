"""Tests for the typed failure of a malformed relay section."""

from __future__ import annotations

from pathlib import Path

import pytest

from biff.commands.relay_check import LocalRelayCheck
from biff.wire.relay_config import RelayFile
from biff.wire.relay_config_error import RelayConfigError


class TestRelayConfigError:
    def test_wrong_shape_raises_relay_config_error(self) -> None:
        with pytest.raises(RelayConfigError):
            RelayFile.parse("config.yaml", {"relay": "nats://host"})

    def test_is_still_a_system_exit(self) -> None:
        with pytest.raises(SystemExit):
            RelayFile.parse("config.yaml", {"relay": ["nats"]})

    def test_notify_warning_reports_a_malformed_section(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def parse(_name: str, _raw: dict[str, object]) -> RelayFile:
            raise RelayConfigError("config.yaml: bad relay")

        monkeypatch.setattr(RelayFile, "parse", parse)
        warning = LocalRelayCheck.notify_warning(tmp_path)
        assert warning is not None
        assert "bad relay" in warning

    def test_notify_warning_propagates_an_unrelated_exit(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def parse(_name: str, _raw: dict[str, object]) -> RelayFile:
            raise SystemExit(1)

        monkeypatch.setattr(RelayFile, "parse", parse)
        with pytest.raises(SystemExit) as caught:
            LocalRelayCheck.notify_warning(tmp_path)
        assert not isinstance(caught.value, RelayConfigError)
