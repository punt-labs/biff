"""A failed install step stops, names itself, keeps earlier work, and reruns clean."""

from __future__ import annotations

from pathlib import Path

from tests import test_native_cli as host

# Re-binding the fixture makes pytest collect it from this module.
native = host.native


def test_failed_step_keeps_completed_steps_and_rerun_repairs(native: Path) -> None:
    (native / "fail").touch()
    output = host.cli("install", "--plugins", "claude,pi,opencode", code=1)
    assert "rollback" not in output.lower()
    assert (native / "pi").exists()
    assert (native / "market").exists()
    assert (native / ".punt-labs/mcp-proxy/biff.toml").exists()
    (native / "fail").unlink()
    repaired = host.cli("install", "--plugins", "claude,pi,opencode")
    assert "All required checks passed" in repaired
    assert all((native / name).exists() for name in ("claude", "pi", "opencode"))


def test_a_failed_doctor_check_keeps_every_installed_host(native: Path) -> None:
    (native / "bad-doctor").touch()
    output = host.cli("install", "--plugins", "claude,pi,opencode", code=1)
    assert "rollback" not in output.lower()
    assert "required check(s) failed" in output
    assert all((native / name).exists() for name in ("claude", "pi", "opencode"))


def test_failed_step_is_named_with_its_reason(native: Path) -> None:
    (native / "fail").touch()
    output = host.cli("install", "--plugins", "claude,pi,opencode", code=1)
    assert "opencode" in output
    assert "Biff install:" in output
