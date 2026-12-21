"""Keep publisher enrollment isolated from all artifact jobs."""

from __future__ import annotations

from pathlib import Path

import yaml


def test_bootstrap_is_not_a_release() -> None:
    path = Path(__file__).parents[1] / ".github/workflows/release.yml"
    workflow = yaml.safe_load(path.read_text())
    inputs = workflow[True]["workflow_dispatch"]["inputs"]
    assert inputs["publisher_index"]["default"] == "none"
    jobs = workflow["jobs"]
    assert "publisher_index" in jobs["build"]["if"]
    job = jobs["bootstrap-publisher"]
    assert "refs/heads/main" in job["if"]
    assert job["permissions"] == {"id-token": "write"}
    assert "testpypi" in job["environment"] and "release" in job["environment"]
    assert len(job["steps"]) == 1
    script = job["steps"][0]["with"]["script"]
    assert "mint-token" in script and "burn-token" in script
    assert "upload" not in script and "checkout" not in script
