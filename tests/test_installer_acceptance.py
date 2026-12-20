"""Check the offline installer observer independently of the fixture checker."""

from importlib.metadata import version
from pathlib import Path

import pytest

from tools.installer_acceptance.native import Catalog


def test_native_registration(tmp_path: Path) -> None:
    catalog = Catalog(tmp_path, version("punt-biff"), "4.5.6", "local")
    for spec in ("@punt-labs/biff-opencode@latest", "@other/biff@1.2.3"):
        with pytest.raises(ValueError):
            catalog.change("opencode", ["plugin", "add", spec])
    with pytest.raises(ValueError):
        catalog.change(
            "devin",
            ["plugins", "install", "punt-labs/biff#devin-plugin", "--cloud", "--yes"],
        )
    assert catalog.inventory() == {}
    args = ["plugin", "add", f"@punt-labs/biff-opencode@{catalog.release}"]
    catalog.change("opencode", args)
    assert catalog.inventory()["opencode"]["components"] == ["server", "tui"]
    catalog.change("opencode", args)
    with pytest.raises(ValueError, match="multiple"):
        catalog.inventory()
