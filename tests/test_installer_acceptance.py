"""Check the offline installer observer independently of the fixture checker."""

from __future__ import annotations

import json
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from importlib.metadata import version
from pathlib import Path

import pytest

from biff.wire.process_run import ProcessRun
from tools.installer_acceptance.adapter import reset_logs
from tools.installer_acceptance.audit import Audit, mutations, paths, tracer
from tools.installer_acceptance.manager import query, uv
from tools.installer_acceptance.native import ROOT, Catalog
from tools.installer_acceptance.observe import (
    deliveries,
    injected,
    preview,
    snapshot,
    transport,
)
from tools.installer_acceptance.proxy import PROFILE, attributed, validate
from tools.installer_acceptance.sandbox import Case, Sandbox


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


def test_transient_write(tmp_path: Path) -> None:
    target = tmp_path / "home/.claude/settings.json"
    trace = (
        f'12 openat(AT_FDCWD, "{target}", O_WRONLY|O_TRUNC) = 3<{target}>\n'
        f'12 unlink("{target}") = 0'
    )
    assert list(mutations(tmp_path, trace)) == ["home/.claude/settings.json"] * 2


def test_delete_paths_with_and_without_directory_descriptor() -> None:
    assert paths('12 unlink("policy") = 0') == ["policy"]
    assert paths('12 unlinkat(4</home/test>, "policy", 0) = 0') == ["/home/test/policy"]


def test_overlap() -> None:
    rows = [(1, 3, "a", "1", "a", "1"), (3, 5, "b", "2", "b", "2")]
    assert not attributed(rows)
    rows[1] = (2, 5, "b", "2", "a", "1")
    assert not attributed(rows)
    rows[1] = (2, 5, "b", "2", "b", "2")
    assert attributed(rows)


def test_incomplete_routing_is_not_an_injected_failure(tmp_path: Path) -> None:
    (tmp_path / "deliveries").write_text(json.dumps([1, 3, "a", "1", "b", "2"]))
    assert injected(tmp_path, "attribution failed", "") is None


@pytest.mark.parametrize("replacement", ["version = true", "version = 1\nunknown = 1"])
def test_reject_invalid_v1_profile(tmp_path: Path, replacement: str) -> None:
    source = ROOT / "packages/punt-biff-cli/src/biff/cli/biff.toml"
    profile = tmp_path / "biff.toml"
    profile.write_text(source.read_text().replace("version = 1", replacement))
    profile.chmod(0o600)
    with pytest.raises(ValueError):
        validate(profile)


def test_concurrent_edit_rewritten_then_restored(tmp_path: Path) -> None:
    target = tmp_path / "home" / PROFILE
    target.parent.mkdir(parents=True)
    target.write_text("external")
    marker = tmp_path / "edited"
    marker.write_text("external")
    trace = "\n".join(
        f'12 openat(AT_FDCWD, "{path}", O_WRONLY|O_TRUNC) = 3<{path}>'
        for path in [target, marker, target, target]
    )
    audit = Audit()
    audit.measure(tmp_path, trace, {"proxy"})
    assert "home/" + PROFILE in audit.protected


def test_devin_stage_requires_proxy_selection_and_exact_path(tmp_path: Path) -> None:
    base = "home/.punt-labs/mcp-proxy"
    stage = f"{base}/.biff-devin-a0b1c2_d"
    protected = [
        f"{stage}.bak",
        f"{base}/.biff-devin-short",
        f"{base}/other/.biff-devin-a0b1c2_d",
    ]
    trace = "\n".join(f'12 unlink("{tmp_path / p}") = 0' for p in [stage, *protected])
    audit = Audit()
    audit.measure(tmp_path, trace, {"proxy"})
    assert audit.protected == protected
    assert not audit.unexpected

    unselected = Audit()
    unselected.measure(tmp_path, trace, set())
    assert unselected.unexpected == [stage]


def test_unrelated_extension_and_token_are_protected(tmp_path: Path) -> None:
    names = [
        "runtime/credentials",
        "repo/.punt-labs/local/biff/.gitignore",
        "home/.punt-labs/mcp-proxy/biff.foreign",
        "home/.pi/agent/npm/node_modules/other/package.json",
        "home/.punt-labs/biff/run/serve.token",
    ]
    trace = "\n".join(f'12 unlink("{tmp_path / name}") = 0' for name in names)
    audit = Audit()
    audit.measure(tmp_path, trace, {"pi"})
    assert audit.protected == names


def test_empty_selection(tmp_path: Path) -> None:
    box = Sandbox(tmp_path, Case([]))
    assert preview(box, "plugins: pi\nSelected plugins: none") == {"plan": []}


def test_leftover_directory(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    baseline = snapshot(home)
    (home / "leftover").mkdir()
    assert snapshot(home) != baseline


def test_policy_and_preview(tmp_path: Path) -> None:
    box = Sandbox(tmp_path, Case([], hosts={"devin": "installed-disabled"}))
    box.home.mkdir()
    box.catalog.register("devin", enabled=False)
    assert query(box.catalog, "devin", ["plugins", "list"], "") == (
        "biff (local) punt-labs/biff#devin-plugin disabled"
    )
    assert preview(box, "")["active"] is None
    result = preview(
        box,
        "devin: present=true installable=true installed=true "
        "active=false authenticated=true",
    )
    assert result["active"] is False
    assert result["authenticated"] is True
    assert json.loads(box.case.policy())["devin_cloud"] is False
    with pytest.raises(ValueError):
        uv(tmp_path, ["tool", "install", "--force", "punt-biff==0.1.0"], "1.0.0")


@pytest.mark.skipif(not shutil.which("strace"), reason="Linux trace integration")
def test_reverted_writes(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    trace = tmp_path / "trace"
    command = (
        "from pathlib import Path\np = Path('policy')\np.write_text('x')\np.unlink()"
    )
    ProcessRun(
        [*tracer(trace), sys.executable, "-c", command], cwd=home, timeout=5
    ).require_text()
    audit = Audit()
    audit.measure(tmp_path, trace.read_text(), set())
    assert "home/policy" in audit.protected


@pytest.mark.parametrize("misroute", [True, False])
def test_real_proxy_calls(tmp_path: Path, *, misroute: bool) -> None:
    box = Sandbox(tmp_path, Case(["--plugins", "claude"]))
    box.bin.mkdir()
    profile = box.home / PROFILE
    profile.parent.mkdir(parents=True)
    shutil.copyfile(ROOT / "packages/punt-biff-cli/src/biff/cli/biff.toml", profile)
    profile.chmod(0o600)
    proxy = box.bin / "mcp-proxy"
    box.stub(proxy, "0.7.0")
    prefix = [str(proxy), "--config", "biff", "--profile-version", "1"]
    if misroute:
        (tmp_path / "prior").write_bytes(profile.read_bytes() + b"# old\n")
        (tmp_path / "fault").write_text("second-session-misattributed")
    ProcessRun([*prefix, "--check-config"], env=box.env, timeout=5).require_text()

    def deliver(i: int) -> str:
        env = box.env | {"CLAUDE_CODE_SESSION_ID": f"session{i}", "CLAUDE_PID": str(i)}
        result = ProcessRun(
            [*prefix, "--hook", "pre-tool-stamp"],
            env=env,
            timeout=5,
            stdin=json.dumps(
                {
                    "session_id": f"session{i}",
                    "bridge": "claude",
                    "tool_name": "mcp__tty__who",
                    "hook_event_name": "PreToolUse",
                    "tool_input": {},
                }
            ),
        ).require_text()
        return str(
            json.loads(result)["hookSpecificOutput"]["updatedInput"]["_caller"][
                "session_id"
            ]
        )

    with ThreadPoolExecutor(2) as pool:
        received = list(pool.map(deliver, [1, 2]))
    assert (received == ["session1", "session2"]) != misroute
    assert attributed(deliveries(tmp_path)) != misroute
    report = transport(box, "Verified bridges: claude", ["claude"])
    assert report["proxy"] != misroute
    if not misroute:
        combined = "Verified bridges: claude,opencode"
        assert not transport(box, combined, ["claude", "opencode"])["proxy"]
        with ThreadPoolExecutor(2) as pool:
            assert list(pool.map(deliver, [3, 4])) == ["session3", "session4"]
        assert attributed(deliveries(tmp_path))
        assert not transport(box, combined, ["claude", "opencode"])["proxy"]
    if misroute:
        assert (
            injected(tmp_path, "attribution failed", "")
            == "second-session-misattributed"
        )
    reset_logs(tmp_path)
    assert not deliveries(tmp_path)
