"""A success banner alone cannot certify the offline core install."""

from __future__ import annotations

from pathlib import Path
from subprocess import CompletedProcess

import pytest

from tools.installer_acceptance.adapter import measure
from tools.installer_acceptance.sandbox import Case, Sandbox


@pytest.mark.parametrize("defect", ["summary", "missing", "public", "symlink", "ok"])
def test_core_evidence(tmp_path: Path, defect: str) -> None:
    class ReportedInstall(Sandbox):
        def install(
            self, argv: list[str], env: dict[str, str]
        ) -> CompletedProcess[str]:
            assert not env
            (self.root / "trace").touch()
            output = "All required checks passed.\n"
            if defect != "summary":
                output += "  ✓ Relay: local filesystem relay (not in a repo)\n"
                output += "  ✓ biffd unit: no service manager here; unsupervised\n"
            return CompletedProcess(argv, 0, stdout=output)

    box = ReportedInstall(tmp_path, Case(["--plugins", "none"]))
    data = box.home / ".punt-labs/biff"
    data.mkdir(parents=True, mode=0o700)
    for name in ("active", "current", "logs", "sessions", "unread"):
        (data / name).mkdir(mode=0o700)
    logs = data / "logs"
    if defect == "public":
        logs.chmod(0o755)
    if defect in {"missing", "symlink"}:
        logs.rmdir()
    if defect == "symlink":
        logs.symlink_to(data / "active")
    assert measure(box, box.case.argv, {}, set())["core"] is (defect == "ok")
