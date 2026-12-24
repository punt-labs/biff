"""Check what a signed-in Devin inventory does and does not establish."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

from tools import devin_deployment as deployment
from tools.devin_deployment import PLUGIN, Inventory, profile_status


@pytest.mark.parametrize(
    ("listing", "expected"),
    [
        ("", "unavailable"),
        ("Plugins  0 installed", "absent"),
        ("  \u2022 biff v1.2.3", "source missing"),
        ("biff unversioned /folder\nbiff v1.0 /other", "duplicate"),
        ("biff v1.0 /folder disabled", "disabled"),
        ("biff (managed) other", "managed"),
        ("biff (personal) other", "personal"),
        ("biff (cloud) other", "cloud"),
        ("biff v1.0 https://github.com/punt-labs/biff#plugins/devin", "scope unknown"),
        ("biff (local) other", "unverified"),
    ],
)
def test_ambiguous_or_protected_registration(listing: str, expected: str) -> None:
    result = Inventory(listing, "Source /folder", "Source plugin /folder")
    assert result.scope() == expected
    assert not result.matches()


def test_linked_source_and_effective_server(tmp_path: Path) -> None:
    path = tmp_path / "private checkout"
    shutil.copytree(PLUGIN, path)
    listing = f"  biff unversioned {path}"
    info = (
        f"Source  {path}\nruns: python3 -I -S "
        '"$DEVIN_PLUGIN_ROOT/scripts/biff_session.py" session-start'
    )
    command = f"Command  python3 -I -S {path}/scripts/biff_session.py mcp"
    mcp = f"Source  plugin {path}\n{command}"
    current = Inventory(listing, info, mcp)
    assert current.scope() == "linked local"
    assert current.matches()
    placeholder = (
        "Command  python3 -I -S ${CLAUDE_PLUGIN_ROOT}/scripts/biff_session.py mcp"
    )
    assert Inventory(listing, info, f"Source  plugin {path}\n{placeholder}").matches()
    bad_placeholder = placeholder.replace("CLAUDE_PLUGIN_ROOT", "OTHER_ROOT")
    assert not Inventory(
        listing, info, f"Source  plugin {path}\n{bad_placeholder}"
    ).matches()
    assert not Inventory(listing, info + "-unexpected", mcp).matches()
    assert not Inventory(listing, info + "\nStatus disabled", mcp).matches()
    executable = path / "scripts/biff-tool-output.sh"
    executable.chmod(0o644)
    assert not current.matches()
    executable.chmod(0o755)
    assert not Inventory(listing, info, f"Source user\n{command}").matches()
    assert not Inventory(listing, info, mcp.replace(" -S ", " -s ")).matches()
    assert not Inventory(listing, info, mcp.replace("plugin ", "plugin /x")).matches()
    assert not Inventory(listing, info.replace("session-start", "other"), mcp).matches()
    script = path / "scripts/biff_attach.py"
    script.write_text("old build")
    assert not current.matches()
    script.unlink()
    script.symlink_to(PLUGIN / "scripts/biff_attach.py")
    assert not current.matches()


def test_private_profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    profile = tmp_path / ".punt-labs/mcp-proxy/devin.toml"
    assert profile_status() == "missing"
    profile.parent.parent.mkdir(mode=0o700)
    profile.parent.mkdir(mode=0o700)
    profile.write_bytes((PLUGIN / "profile/devin.toml").read_bytes())
    profile.chmod(0o600)
    assert profile_status() == "owned 0600 matching"
    profile.write_text("do-not-print")
    assert profile_status() == "owned 0600 different"
    profile.chmod(0o644)
    assert profile_status() == "unsafe"
    profile.unlink()
    profile.symlink_to(PLUGIN / "profile/devin.toml")
    assert profile_status() == "unsafe"


def test_signed_out_is_not_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def signed_out(*args: str, **_kwargs: Path) -> str:
        if args == ("devin", "auth", "status"):
            return "Not logged in\nprivate-data"
        assert args[:2] not in {("devin", "plugins"), ("devin", "mcp")}
        return ""

    def installed(_root: Path) -> Path:
        return Path(sys.executable)

    monkeypatch.setattr(deployment, "query", signed_out)
    monkeypatch.setattr(deployment, "installed_python", installed)
    monkeypatch.setenv("HOME", str(tmp_path))
    marker = tmp_path / ".punt-labs/biff/enabled"
    marker.parent.mkdir(parents=True)
    marker.touch()
    assert not deployment.inspect(tmp_path)
    output = capsys.readouterr().out
    assert "signed-in inventory: False" in output
    assert "private-data" not in output
    assert str(tmp_path) not in output


def test_service_must_be_the_answering_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    python = tmp_path / "bin/python"
    python.parent.mkdir()
    daemon = python.with_name("biffd")
    daemon.touch()
    other = tmp_path / "other"
    other.touch()
    status = "health: ok\nversion: 1.31.0\npid: 123\n"
    for pid, path, expected in (
        (123, daemon, "same service executable and PID"),
        (123, other, "different service executable"),
        (456, daemon, "not matched to user service"),
    ):
        unit = f"MainPID={pid}\nExecStart={{ path={path} ; argv[]=biffd }}\n"

        def show(*_args: str, value: str = unit) -> str:
            return value

        monkeypatch.setattr(deployment, "query", show)
        assert deployment.service(status, python) == expected
        assert deployment.service("health: not answering", python) == "unverified"


def test_candidate_interpreter_resolves_matching_sources() -> None:
    assert deployment.package_source(Path(sys.executable)) == "matching Python sources"


@pytest.mark.parametrize("name", ["commands/doctor.py", "harness/obsolete.py"])
def test_mixed_installation_is_not_matching(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    extra = tmp_path / "biff" / name
    extra.parent.mkdir(parents=True)
    extra.write_text("# from another installation\n")
    query = deployment.query

    def mixed(*args: str, cwd: Path = deployment.ROOT) -> str:
        if args[0] == sys.executable:
            setup = f"import sys; sys.path.insert(0, {str(tmp_path)!r})\n"
            return query(*args[:-1], setup + args[-1], cwd=cwd)
        return query(*args, cwd=cwd)

    monkeypatch.setattr(deployment, "query", mixed)
    assert deployment.package_source(Path(sys.executable)).startswith("different")
