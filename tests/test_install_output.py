"""Check the interactive installer and its plain text fallback."""

from __future__ import annotations

import io
import sys

import pytest
import typer

from biff.cli.install import Host, InstallPlan
from biff.cli.install_output import InstallOutput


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
    assert "Devin skipped (Devin: preserved local checkout)" in text
    assert "Pi 1.9.0 ✓ Selected" in text
    assert "OpenCode ineligible (identity)" in text


def test_plain_output_retains_host_reasons(capsys: pytest.CaptureFixture[str]) -> None:
    plan = InstallPlan((Host("pi", reason="unsupported"),), explicit=True)
    InstallOutput(plan).show("Preview")
    output = capsys.readouterr().out
    assert "Selected plugins: none\npi: unsupported" in output
    assert "Verified" not in output


def test_interactive_diagnostics_show_failure_detail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stream = Terminal()
    monkeypatch.setattr(sys, "stdout", stream)
    view = InstallOutput(InstallPlan((), explicit=False))
    with view.diagnostics():
        typer.echo("long machine report")
        typer.echo("  ○ gh CLI: not authenticated (run: gh auth login)")
    assert "long machine report" not in stream.getvalue()
    assert "Required checks passed" in stream.getvalue()
    assert "gh auth login" not in stream.getvalue()
    assert "optional" in stream.getvalue().lower()
    assert "biff doctor" in stream.getvalue()
    with pytest.raises(RuntimeError), view.diagnostics():
        typer.echo("daemon version mismatch")
        raise RuntimeError("doctor failed")
    assert "daemon version mismatch" in stream.getvalue()


def test_no_color_success(monkeypatch: pytest.MonkeyPatch) -> None:
    stream = Terminal()
    monkeypatch.setattr(sys, "stdout", stream)
    monkeypatch.setenv("NO_COLOR", "1")
    InstallOutput(InstallPlan((Host("pi"),), explicit=False)).complete()
    assert stream.getvalue() == "✓ Verified: Pi\n"


def test_activation_notice_does_not_require_manual_restart(
    capsys: pytest.CaptureFixture[str],
) -> None:
    InstallOutput(InstallPlan((Host("claude"),), explicit=False)).complete()
    text = capsys.readouterr().out
    assert "Restart" not in text
    assert "next Claude Code session" in text
