"""Check Devin destination and manager support independently of the CLI."""

from __future__ import annotations

from pathlib import Path

import pytest

from biff.cli.devin_install import DevinRegistration
from biff.cli.harness_receipt import HarnessReceipt


def test_scope_selection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    hosts = ("devin",)
    local = DevinRegistration.SOURCE
    cloud = f"cloud:{local}"
    assert DevinRegistration.resolve(None, hosts) == local
    receipt = HarnessReceipt("devin")
    receipt.record(cloud)
    assert DevinRegistration.resolve(None, hosts) == cloud
    assert DevinRegistration.resolve("local", hosts) == local
    assert DevinRegistration.select("cloud") == cloud
    assert DevinRegistration(cloud).flag() == "--cloud"
    assert DevinRegistration(local).flag() == "--local"
    with pytest.raises(ValueError, match="local or cloud"):
        DevinRegistration.select("personal")
    receipt.record("unknown")
    assert DevinRegistration.resolve(None, ("pi",)) == local
    with pytest.raises(RuntimeError, match="invalid receipt target"):
        DevinRegistration.resolve(None, hosts)


def test_cloud_requires_explicit_manager_support() -> None:
    def local_only(*args: str) -> str:
        if args == ("auth", "status"):
            return "Logged in"
        assert args == ("plugins", "install", "--help")
        return "--local --cloud-preview"

    registration = DevinRegistration(DevinRegistration.select("cloud"))
    with pytest.raises(PermissionError, match="explicit cloud scope"):
        registration.inventory(local_only)
