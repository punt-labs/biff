"""Check the interactive installer and its plain text fallback."""

from __future__ import annotations

import io
import sys
from typing import TYPE_CHECKING

from biff.cli.install import Host, InstallPlan
from biff.cli.install_output import InstallOutput

if TYPE_CHECKING:
    import pytest


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_preview_at_narrow_width(monkeypatch: pytest.MonkeyPatch) -> None:
    stream = Terminal()
    monkeypatch.setattr(sys, "stdout", stream)
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("COLUMNS", "42")
    hosts = (
        Host("claude", reason="missing"),
        Host("devin", reason="skipped (Devin: preserved local checkout)"),
        Host("pi", version="1.9.0"),
        Host("opencode", reason="ineligible (identity)"),
    )
    InstallOutput(InstallPlan(hosts, explicit=False)).show("Preview")
    lines = stream.getvalue().splitlines()
    text = " ".join(stream.getvalue().split())
    assert all(len(line) <= 42 for line in lines)
    assert "\x1b" not in text
    assert "Claude Code Not found" in text
    assert "Devin preserved local checkout" in text
    assert "Pi 1.9.0 ✓ Selected" in text
    assert "OpenCode ineligible (identity)" in text


def test_plain_output_retains_host_reasons(capsys: pytest.CaptureFixture[str]) -> None:
    plan = InstallPlan((Host("pi", reason="unsupported"),), explicit=True)
    InstallOutput(plan).show("Preview")
    output = capsys.readouterr().out
    assert "Selected plugins: none\npi: unsupported" in output
    assert "Verified" not in output
