"""Exercise installed transport selection and concurrent attribution."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from biff.cli import bridge_policy
from biff.cli.bridge_policy import BridgePlan


@pytest.fixture
def private(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    source = Path(bridge_policy.__file__)
    for name in ("bridge_policy.json", "biff.toml", "devin.toml"):
        (tmp_path / name).write_bytes(source.with_name(name).read_bytes())
    monkeypatch.setattr(bridge_policy, "__file__", str(tmp_path / source.name))
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


def configure(home: Path, **changes: object) -> None:
    path = home / "bridge_policy.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), **changes}))


def proxy(home: Path, version: str, reply: str = "caller") -> None:
    binary = home / "mcp-proxy"
    binary.write_text(f"""#!{sys.executable}
import json, os, pathlib, sys, time
if sys.argv[1:] == ["--version"]:
    print("mcp-proxy {version}")
    sys.exit()
assert sys.argv[1:] == [
    "--config", "biff", "--profile-version", "1", "--hook", "pre-tool-stamp"
]
data = json.load(sys.stdin)
sid, pid = os.environ["CLAUDE_CODE_SESSION_ID"], os.environ["CLAUDE_PID"]
assert data["session_id"] == sid and data["tool_input"] == {{}}
assert data["tool_name"] == "mcp__tty__who"
os.kill(int(pid), 0)
root = pathlib.Path.home()
(root / (sid + ".request")).write_text(pid)
deadline = time.monotonic() + 3
while len(list(root.glob("*.request"))) < 2:
    assert time.monotonic() < deadline
    time.sleep(.01)
caller = dict(session_id=sid, agent_id=pid)
print(json.dumps(dict(hookSpecificOutput=dict(updatedInput=dict(_caller={reply})))))
""")
    binary.chmod(0o700)


def test_default_selection(private: Path) -> None:
    plan = BridgePlan.resolve(("pi", "claude", "devin", "opencode"))
    assert plan.bridges == ("claude", "devin")
    assert not plan.devin_cloud
    direct = BridgePlan.resolve(("pi", "opencode"))
    direct.preflight()
    direct.verify()
    configure(private, direct=["claude"], devin_cloud=True)
    mandatory = BridgePlan.resolve(("claude", "pi"))
    assert mandatory.bridges == ("claude",)
    assert mandatory.devin_cloud


def test_devin_offline_needs_bridge(private: Path) -> None:
    configure(private, offline=True)
    with pytest.raises(ValueError, match="no-bridge"):
        BridgePlan.resolve(("devin", "opencode")).preflight()


def test_devin_profile_matches_launcher() -> None:
    source = Path(bridge_policy.__file__).with_name("devin.toml")
    plugin = Path(__file__).parents[1] / "plugins/devin/profile/devin.toml"
    assert source.read_bytes() == plugin.read_bytes()


def test_development_proxy_only_satisfies_default_floor(private: Path) -> None:
    proxy(private, "dev")
    plan = BridgePlan.resolve(("claude",))
    plan.preflight()
    plan.verify()
    configure(private, minimum="0.8.0")
    with pytest.raises(ValueError, match="proxy-too-old"):
        BridgePlan.resolve(("claude",)).preflight()


def test_numeric_minimum(private: Path) -> None:
    configure(private, direct=[], minimum={"devin": "0.9.0", "opencode": "0.10.0"})
    plan = BridgePlan.resolve(("devin", "pi", "opencode"))
    assert plan.bridges == ("devin", "opencode")
    proxy(private, "0.9.99")
    with pytest.raises(ValueError, match=r"proxy-too-old.*0\.10\.0"):
        plan.preflight()
    proxy(private, "0.11.0")
    before = (private / "mcp-proxy").read_bytes()
    plan.preflight()
    assert before == (private / "mcp-proxy").read_bytes()


def test_missing_online_is_checked_again_after_provision(private: Path) -> None:
    (private / "brew").touch(mode=0o700)
    plan = BridgePlan.resolve(("claude",))
    plan.preflight()
    with pytest.raises(ValueError, match="no-bridge"):
        plan.verify()
    proxy(private, "0.6.9")
    with pytest.raises(ValueError, match="proxy-too-old"):
        plan.verify()


@pytest.mark.parametrize("value", ["challenge-response", "run-directory"])
def test_profile_requires_auth_and_discovery(private: Path, value: str) -> None:
    profile = private / "biff.toml"
    profile.write_text(profile.read_text().replace(value, "none"))
    with pytest.raises(ValueError, match=f"missing-capability.*{value}"):
        BridgePlan.resolve(("claude",)).preflight()


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"offline": True}, "no-bridge"),
        ({"schema": 2}, "incompatible-schema"),
        ({"capabilities": ["http", "websocket", "claude"]}, "missing-capability"),
        ({"capabilities": ["challenge-response"]}, "missing-capability"),
    ],
)
def test_reject_before_provision(
    private: Path, change: dict[str, object], reason: str
) -> None:
    configure(private, **change)
    before = list(private.iterdir())
    with pytest.raises(ValueError, match=reason):
        BridgePlan.resolve(("claude",)).preflight()
    assert list(private.iterdir()) == before


def test_concurrent_calls(private: Path, capsys: pytest.CaptureFixture[str]) -> None:
    proxy(private, "0.7.0")
    BridgePlan.resolve(("claude",)).verify()
    output = capsys.readouterr().out
    requests = list(private.glob("*.request"))
    assert len({p.read_text() for p in requests}) == 2
    for request in requests:
        assert request.stem in output and request.read_text() in output


def test_two_workers_cover_both_profiles(private: Path) -> None:
    proxy(private, "0.7.0")
    command = private / "mcp-proxy"
    command.write_text(command.read_text().replace('"biff"', "sys.argv[2]"))
    BridgePlan.resolve(("claude", "devin")).verify()
    calls = [p.read_text() for p in private.glob("*.request")]
    assert len(calls) == 4
    assert len(set(calls)) == 2


@pytest.mark.parametrize(
    "reply", ["{}", "dict(caller, agent_id='0')", "dict(caller, session_id='other')"]
)
def test_reject_misrouting(private: Path, reply: str) -> None:
    proxy(private, "0.7.0", reply)
    with pytest.raises(ValueError, match="attribution") as error:
        BridgePlan.resolve(("claude",)).verify()
    assert "other" not in str(error.value)


def test_claude_only_proxy_cannot_verify_devin(private: Path) -> None:
    configure(private, direct=[])
    proxy(private, "0.7.0")
    with pytest.raises(ValueError, match="attribution"):
        BridgePlan.resolve(("devin",)).verify()
