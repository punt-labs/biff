"""Validate the OpenCode release artifact and its Python wheel pin."""

from __future__ import annotations

import json
from hashlib import file_digest
from pathlib import Path
from zipfile import ZipFile

import pytest
import yaml

from tools.opencode_release import build


def test_asset_available_before_pypi_and_promotion_after_smokes() -> None:
    workflow = Path(__file__).parents[1] / ".github/workflows/release.yml"
    jobs = yaml.safe_load(workflow.read_text())["jobs"]
    assert "opencode-release" in jobs["pypi"]["needs"]
    assert set(jobs["opencode-release"]["needs"]) == {
        "test-install",
        "relay-image-test",
    }
    assert set(jobs["promote-release"]["needs"]) == {
        "published-smoke",
        "published-image-smoke",
    }


def test_release_pin_matches_reproducible_archive(tmp_path: Path) -> None:
    source = tmp_path / "plugins/opencode"
    for name in ("src/index.ts", "node_modules/ws/index.js", "LICENSE", "user.env"):
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name)
    (source / "package.json").write_text(
        '{"version":"1.2.3","name":"@punt-labs/biff-opencode"}'
    )
    cli = tmp_path / "packages/punt-biff-cli/src/biff/cli"
    cli.mkdir(parents=True)
    target = build(tmp_path, "1.2.3")
    assert target.name == "biff-opencode-1.2.3.zip"
    with target.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    pin = json.loads((cli / "opencode.json").read_text())
    assert pin["version"] == "1.2.3"
    assert pin["sha256"] == digest
    assert len(pin["tree"]) == 64
    with ZipFile(target) as archive:
        assert set(archive.namelist()) == {
            "src/index.ts",
            "node_modules/ws/index.js",
            "LICENSE",
            "package.json",
        }
    before = target.read_bytes()
    (source / "src/index.ts").touch()
    assert build(tmp_path, "1.2.3").read_bytes() == before
    with pytest.raises(ValueError, match="version"):
        build(tmp_path, "1.2.4")
