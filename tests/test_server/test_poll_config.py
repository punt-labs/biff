"""Tests for poll_config MCP tools — set_poll_interval / get_poll_status."""

from __future__ import annotations

from typing import TYPE_CHECKING

import yaml

from biff.models import BiffConfig
from biff.nats_relay import NatsRelay
from biff.relay import LocalRelay
from tests._daemon_rig import DaemonCaller, DaemonRig, rig, running

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

    from biff.daemon.relays import ResolvedSession
    from biff.relay import Relay
    from tests._state import StateFields

__all__ = ["rig"]

_TEST_REPO = "_test-server"


async def _caller(
    rig: DaemonRig,
    tmp_path: Path,
    *,
    poll_interval: float = 2.0,
    nats: bool = False,
    unread: bool = False,
) -> DaemonCaller:
    config = BiffConfig(user="kai", repo_name=_TEST_REPO, poll_interval=poll_interval)
    fields: StateFields = {"repo_root": tmp_path}
    if nats:
        fields["relay"] = _nats_relay()
    if unread:
        fields["unread_path"] = tmp_path / "unread.json"
    return await rig.client("kai", config=config, **fields)


async def _description(caller: DaemonCaller, tool_name: str) -> str:
    tools = await caller.client.list_tools()
    return next(t.description or "" for t in tools if t.name == tool_name)


def _nats_relay() -> NatsRelay:
    """A NATS-backed relay that never dials: the tools' text depends on its type."""
    return NatsRelay(url="nats://localhost:4222", stream_prefix="biff-dev")


class _IdleRelay(LocalRelay):
    """A relay that has made no request, as a fresh NATS relay has not."""

    total_attempts = 0
    total_timeouts = 0


class _BusyRelay(LocalRelay):
    """A relay that counts 20 requests and 1 timeout, as the NATS relay does."""

    total_attempts = 20
    total_timeouts = 1


class TestSetPollInterval:
    async def test_set_valid_seconds(self, rig: DaemonRig, tmp_path: Path) -> None:
        kai = await _caller(rig, tmp_path)
        result = await kai.call("set_poll_interval", interval="5s")
        assert "5s" in result
        assert "nudges start now" in result

    async def test_set_valid_minutes(self, rig: DaemonRig, tmp_path: Path) -> None:
        kai = await _caller(rig, tmp_path)
        result = await kai.call("set_poll_interval", interval="2m")
        assert "2m" in result
        assert "after a restart" in result

    async def test_disable(self, rig: DaemonRig, tmp_path: Path) -> None:
        kai = await _caller(rig, tmp_path)
        result = await kai.call("set_poll_interval", interval="n")
        assert "off" in result.lower()
        assert "nudges stop now" in result

    async def test_disable_response_says_arrivals_do_not_need_polling(
        self, rig: DaemonRig, tmp_path: Path
    ) -> None:
        kai = await _caller(rig, tmp_path)
        result = await kai.call("set_poll_interval", interval="n")
        assert "off" in result.lower()
        assert "push" in result.lower()
        assert "file watch" in result.lower()
        assert "no timer" in result.lower()

    async def test_invalid_interval(self, rig: DaemonRig, tmp_path: Path) -> None:
        kai = await _caller(rig, tmp_path)
        result = await kai.call("set_poll_interval", interval="banana")
        assert "Invalid" in result

    async def test_persists_to_local_yaml(self, rig: DaemonRig, tmp_path: Path) -> None:
        kai = await _caller(rig, tmp_path)
        # Create the config dir so write succeeds
        config_dir = tmp_path / ".punt-labs" / "biff"
        config_dir.mkdir(parents=True)
        await kai.call("set_poll_interval", interval="10s")

        local_yaml = config_dir / "config.local.yaml"
        assert local_yaml.exists()
        data = yaml.safe_load(local_yaml.read_text())
        assert data["poll_interval"] == 10.0

    async def test_ensures_gitignore(self, rig: DaemonRig, tmp_path: Path) -> None:
        """Persisting a poll interval keeps config.local.yaml out of git."""
        kai = await _caller(rig, tmp_path)
        await kai.call("set_poll_interval", interval="10s")
        gitignore = tmp_path / ".punt-labs" / "biff" / ".gitignore"
        assert gitignore.exists()
        assert "config.local.yaml" in gitignore.read_text()


class TestSetPollIntervalDescription:
    """The description says the server runs no timer for the cadence."""

    async def test_states_the_server_runs_no_timer(
        self, rig: DaemonRig, tmp_path: Path
    ) -> None:
        desc = await _description(await _caller(rig, tmp_path), "set_poll_interval")
        assert "no timer" in desc.lower()

    async def test_names_both_arrival_paths(
        self, rig: DaemonRig, tmp_path: Path
    ) -> None:
        nats = await _caller(rig, tmp_path, nats=True)
        local = await rig.client(
            "eric",
            config=BiffConfig(user="eric", repo_name=_TEST_REPO),
            repo_root=tmp_path,
        )
        for caller in (nats, local):
            desc = await _description(caller, "set_poll_interval")
            assert "push" in desc.lower()
            assert "file watch" in desc.lower()

    async def test_does_not_claim_retired_periodic_work(
        self, rig: DaemonRig, tmp_path: Path
    ) -> None:
        nats = await _caller(rig, tmp_path, nats=True)
        desc = (await _description(nats, "set_poll_interval")).lower()
        for retired in ("backstop", "countdown", "invite expiry", "15x"):
            assert retired not in desc


class TestGetPollStatus:
    async def test_default_interval(self, rig: DaemonRig, tmp_path: Path) -> None:
        kai = await _caller(rig, tmp_path)
        result = await kai.call("get_poll_status")
        assert "active" in result.lower()
        assert "2s" in result

    async def test_disabled(self, rig: DaemonRig, tmp_path: Path) -> None:
        kai = await _caller(rig, tmp_path, poll_interval=0.0)
        result = await kai.call("get_poll_status")
        assert "disabled" in result.lower()

    async def test_minutes_display(self, rig: DaemonRig, tmp_path: Path) -> None:
        kai = await _caller(rig, tmp_path, poll_interval=120.0)
        result = await kai.call("get_poll_status")
        assert "2m" in result

    async def test_biffd_adds_no_timeout_line_for_a_relay_with_no_attempts(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A relay with zero attempts must not append the line: an empty
        # "0 timeout(s) / 0 request(s)" line would be noise, not signal.
        def idle(resolved: ResolvedSession) -> Relay:
            return _IdleRelay(resolved.data_dir)

        async with running(tmp_path, monkeypatch, idle) as rig:
            kai = await _caller(rig, tmp_path)
            result = await kai.call("get_poll_status")
        assert "NATS relay:" not in result

    async def test_biffd_forwards_the_counters_of_the_relay_it_holds(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # This line is the server-side record that lets an
        # operator measure the real timeout rate instead of relying on
        # which timeouts happened to be noticed client-side.
        def busy(resolved: ResolvedSession) -> Relay:
            return _BusyRelay(resolved.data_dir)

        async with running(tmp_path, monkeypatch, busy) as rig:
            kai = await _caller(rig, tmp_path)
            result = await kai.call("get_poll_status")
        assert "NATS relay: 1 timeout(s) / 20 request(s) since server start" in result


class TestParseInterval:
    """Unit tests for _parse_interval helper."""

    def test_seconds(self) -> None:
        from biff.server.tools.poll_config import _parse_interval

        assert _parse_interval("2s") == 2.0
        assert _parse_interval("30s") == 30.0

    def test_minutes(self) -> None:
        from biff.server.tools.poll_config import _parse_interval

        assert _parse_interval("1m") == 60.0
        assert _parse_interval("5m") == 300.0

    def test_hours(self) -> None:
        from biff.server.tools.poll_config import _parse_interval

        assert _parse_interval("1h") == 3600.0
        assert _parse_interval("2h") == 7200.0

    def test_disable(self) -> None:
        from biff.server.tools.poll_config import _parse_interval

        assert _parse_interval("n") is None

    def test_invalid(self) -> None:
        from biff.server.tools.poll_config import _parse_interval

        assert _parse_interval("banana") == -1.0
        assert _parse_interval("") == -1.0

    def test_whitespace_stripped(self) -> None:
        from biff.server.tools.poll_config import _parse_interval

        assert _parse_interval("  5s  ") == 5.0
        assert _parse_interval("  N  ") is None


class TestPollingMarker:
    """``set_poll_interval`` writes the nudge hook's ``.polling`` marker."""

    async def test_setting_an_interval_marks_polling_on(
        self, rig: DaemonRig, tmp_path: Path
    ) -> None:
        kai = await _caller(rig, tmp_path, poll_interval=0, unread=True)
        await kai.call("set_poll_interval", interval="2m")
        assert (tmp_path / "unread.polling").read_text() == "True"

    async def test_turning_polling_off_marks_it_off(
        self, rig: DaemonRig, tmp_path: Path
    ) -> None:
        kai = await _caller(rig, tmp_path, poll_interval=120, unread=True)
        (tmp_path / "unread.polling").write_text("True")
        await kai.call("set_poll_interval", interval="n")
        assert (tmp_path / "unread.polling").read_text() == "False"
