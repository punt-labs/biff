"""Tests for the ``biff_relay`` MCP tool: it writes an explicit relay type."""

from __future__ import annotations

from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
import yaml
from fastmcp.tools.function_tool import FunctionTool

from biff.config import resolve_relay_config
from biff.models import BiffConfig
from tests._daemon_rig import DaemonCaller, DaemonRig, rig

if TYPE_CHECKING:
    from collections.abc import Coroutine

__all__ = ["rig"]


async def _caller(rig: DaemonRig, tmp_path: Path) -> DaemonCaller:
    return await rig.client(
        "kai",
        config=BiffConfig(user="kai", repo_name="_test-relay-tool"),
        hostname="test-host",
        pwd="/test",
        repo_root=tmp_path,
    )


async def _tool(rig: DaemonRig, tmp_path: Path) -> partial[Coroutine[None, None, str]]:
    """``biff_relay`` as an MCP client calls it: ``fn(url=..., relay_type=...)``."""
    return partial((await _caller(rig, tmp_path)).call, "biff_relay")


def _written(tmp_path: Path, name: str = "config.yaml") -> object:
    path = tmp_path / ".punt-labs" / "biff" / name
    return yaml.safe_load(path.read_text())


@pytest.fixture(autouse=True)
def _git_repo(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()


class TestBiffRelayTool:
    async def test_url_writes_an_explicit_nats_type(
        self, rig: DaemonRig, tmp_path: Path
    ) -> None:
        fn = await _tool(rig, tmp_path)
        await fn(url="tls://relay.example:4222")
        assert _written(tmp_path) == {
            "relay": {"type": "nats", "url": "tls://relay.example:4222"}
        }

    async def test_existing_arguments_still_work(
        self, rig: DaemonRig, tmp_path: Path
    ) -> None:
        fn = await _tool(rig, tmp_path)
        await fn(url="nats://host:4222", auth="/creds", local=True)
        assert _written(tmp_path, "config.local.yaml") == {
            "relay": {
                "type": "nats",
                "url": "nats://host:4222",
                "auth": {"credentials": "/creds"},
            }
        }

    async def test_existing_positional_arguments_still_work(
        self, rig: DaemonRig, tmp_path: Path
    ) -> None:
        # Over MCP every argument is named; the tool function itself still takes
        # ``(url, auth, local)`` in that order, for any caller that passes them so.
        tool = await (await _caller(rig, tmp_path)).server.get_tool("biff_relay")
        assert isinstance(tool, FunctionTool)
        await tool.fn("nats://host:4222", "/creds", True)
        assert _written(tmp_path, "config.local.yaml") == {
            "relay": {
                "type": "nats",
                "url": "nats://host:4222",
                "auth": {"credentials": "/creds"},
            }
        }

    async def test_choose_local(self, rig: DaemonRig, tmp_path: Path) -> None:
        fn = await _tool(rig, tmp_path)
        result = await fn(relay_type="local")
        assert _written(tmp_path) == {"relay": {"type": "local"}}
        assert "local" in result
        assert resolve_relay_config(tmp_path) == (None, None, False)

    async def test_choose_demo(self, rig: DaemonRig, tmp_path: Path) -> None:
        fn = await _tool(rig, tmp_path)
        await fn(relay_type="demo", local=True)
        assert _written(tmp_path, "config.local.yaml") == {"relay": {"type": "demo"}}
        assert resolve_relay_config(tmp_path)[0] == "tls://connect.ngs.global"

    @pytest.mark.parametrize("kind", ["local", "demo"])
    async def test_local_and_demo_take_no_url_or_auth(
        self, rig: DaemonRig, tmp_path: Path, kind: str
    ) -> None:
        fn = await _tool(rig, tmp_path)
        assert "Error" in await fn(url="nats://x", relay_type=kind)
        assert "Error" in await fn(auth="/creds", local=True, relay_type=kind)
        assert not (tmp_path / ".punt-labs" / "biff" / "config.yaml").exists()

    async def test_nats_needs_a_url(self, rig: DaemonRig, tmp_path: Path) -> None:
        fn = await _tool(rig, tmp_path)
        assert "Error" in await fn(relay_type="nats")

    async def test_no_arguments_is_an_error(
        self, rig: DaemonRig, tmp_path: Path
    ) -> None:
        fn = await _tool(rig, tmp_path)
        assert "Error" in await fn()

    async def test_unknown_type_is_an_error(
        self, rig: DaemonRig, tmp_path: Path
    ) -> None:
        fn = await _tool(rig, tmp_path)
        assert "Error" in await fn(relay_type="docker")

    async def test_bad_scheme_is_still_rejected(
        self, rig: DaemonRig, tmp_path: Path
    ) -> None:
        fn = await _tool(rig, tmp_path)
        assert "invalid relay URL scheme" in await fn(url="http://x")


class TestBiffRelayKeepsTheConfigUsable:
    async def test_a_switch_that_would_orphan_personal_credentials_is_refused(
        self, rig: DaemonRig, tmp_path: Path
    ) -> None:
        biff_dir = tmp_path / ".punt-labs" / "biff"
        biff_dir.mkdir(parents=True)
        shared = "relay:\n  type: nats\n  url: nats://team:4222\n"
        personal = "relay:\n  auth:\n    token: mine\n"
        (biff_dir / "config.yaml").write_text(shared)
        (biff_dir / "config.local.yaml").write_text(personal)
        fn = await _tool(rig, tmp_path)
        result = await fn(relay_type="local")
        assert "Error" in result
        assert "credentials" in result
        assert (biff_dir / "config.yaml").read_text() == shared
        assert (biff_dir / "config.local.yaml").read_text() == personal
