"""Rehearse a link change with the wheel CLI and a simulated manager."""

from __future__ import annotations

import sys
from pathlib import Path
from tempfile import TemporaryDirectory

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from biff.wire.process_run import ProcessRun
from tests.installer_core_smoke import daemon_health
from tools.installer_acceptance.native import DEVIN, ROOT
from tools.installer_acceptance.observe import snapshot
from tools.installer_acceptance.sandbox import Case, Sandbox

INSTALL = ["biff", "install", "--plugins", "devin", "--devin-scope", "local"]
UNINSTALL = ["biff", "uninstall", "--plugins", "devin"]
REMOVE = ["devin", "plugins", "remove", "biff", "--local"]
BIFF_RUNTIME = {
    "home/.punt-labs/biff",
    "home/.punt-labs/biff/active",
    "home/.punt-labs/biff/current",
    "home/.punt-labs/biff/sessions",
    "home/.punt-labs/biff/unread",
}
FINAL_EXTRA = BIFF_RUNTIME | {
    "home/.punt-labs/biff/excluded-plugins",
    "home/.punt-labs/biff/plugins",
    "home/.punt-labs/biff/run",
    "home/.punt-labs/biff/run/relay-seed",
    "home/.punt-labs/biff/run/serve.token",
    "home/.punt-labs/mcp-proxy/devin.toml",
}


def rehearse(box: Sandbox) -> None:
    box.prepare()
    policy = "biff/cli/bridge_policy.json"
    (box.root / "private" / policy).write_bytes(
        (ROOT / "packages/punt-biff-cli/src" / policy).read_bytes()
    )
    (box.bin / "biffd").symlink_to(Path(sys.executable).with_name("biffd"))
    prior = box.home / "prior-plugin"
    prior.mkdir()
    link = ["devin", "plugins", "install", "--local", str(prior)]

    def operator(args: list[str]) -> None:
        ProcessRun(args, cwd=box.home, env=box.env, timeout=10).require_text()

    operator(link)
    before = snapshot(box.home)
    preview = box.run([*INSTALL, "--dry-run"])
    assert preview.returncode and "preserved local checkout" in preview.stdout
    assert snapshot(box.home) == before
    sys.stdout.write("Before: preview preserved manual link and user files\n")

    operator(REMOVE)
    pre_fail = snapshot(box.home)
    (box.root / "fail-after-add").touch()
    failure = box.run(INSTALL)
    assert failure.returncode and (box.root / "failed-add").is_file(), failure.stdout
    assert not box.catalog.rows("devin")
    post_fail = snapshot(box.home)
    assert set(post_fail) - set(pre_fail) <= BIFF_RUNTIME
    for key, value in pre_fail.items():
        assert post_fail[key] == value, key
    assert not (box.home / ".punt-labs/mcp-proxy/devin.toml").exists()
    operator(link)
    assert box.catalog.rows("devin")[0]["source"] == str(prior)
    daemon_health(box)
    sys.stdout.write("Rollback: failed add removed; operator relinked prior folder\n")

    operator(REMOVE)
    for _ in range(2):
        box.run(INSTALL).check_returncode()
        (row,) = box.catalog.rows("devin")
        assert row["source"] == DEVIN and row["scope"] == "local"
    profile = box.home / ".punt-labs/mcp-proxy/devin.toml"
    bundled = ROOT / "plugins/devin/profile/devin.toml"
    assert profile.read_bytes() == bundled.read_bytes()
    profile.write_text("# customized\n")
    box.run(UNINSTALL).check_returncode()
    assert not box.catalog.rows("devin")
    assert profile.read_text() == "# customized\n"
    operator(link)
    after = snapshot(box.home)
    assert set(after) - set(before) == FINAL_EXTRA
    for key, value in before.items():
        assert after[key] == value, key
    assert not (box.repo / ".punt-labs").exists()
    daemon_health(box)
    sys.stdout.write("After: repeat install, selective removal and profile passed\n")


if __name__ == "__main__":
    with TemporaryDirectory(dir=ROOT / ".tmp") as directory:
        rehearse(Sandbox(Path(directory), Case(INSTALL, path=("devin",))))
