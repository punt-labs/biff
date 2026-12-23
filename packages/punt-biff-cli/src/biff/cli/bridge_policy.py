"""Resolve packaged bridge requirements and prove caller routing through biffd."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from multiprocessing import get_context
from pathlib import Path
from typing import Self
from uuid import uuid4

import typer
from pydantic import AliasPath, BaseModel, ConfigDict, Field, ValidationError

from biff.cli.proxy_install import ProxyInstaller
from biff.wire.process_run import ProcessRun

__all__ = ["BridgePlan"]

_FLOOR = (0, 7, 0)
_PROFILE = {
    "auth": "challenge-response",
    "transport": "websocket",
    "hooks": "http",
    "harness": "claude",
}


class OutdatedProxyError(ValueError):
    """Indicate an online upgrade that the pinned distribution can satisfy."""


class _Policy(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    direct: list[str]
    minimum: str | dict[str, str]
    profile_schema: int = Field(alias="schema")
    capabilities: list[str]
    offline: bool
    devin_cloud: bool

    def needs_bridge(self, host: str) -> bool:
        return host == "claude" or (host != "pi" and host not in self.direct)

    def check_profile(self, name: str) -> None:
        with Path(__file__).with_name(f"{name}.toml").open("rb") as stream:
            profile = tomllib.load(stream)[name]
        if self.profile_schema != 1 or profile.get("version") != 1:
            msg = "incompatible-schema: install a Biff profile with version 1"
            raise ValueError(msg)
        missing = set(_PROFILE.values()).difference(self.capabilities)
        required = {**_PROFILE, "discovery": "run-directory"}
        missing.update(v for k, v in required.items() if profile.get(k) != v)
        if missing:
            msg = f"missing-capability: Biff requires {', '.join(sorted(missing))}"
            raise ValueError(msg)

    def floor(self, hosts: tuple[str, ...]) -> tuple[int, ...]:
        minimum = self.minimum
        versions = (
            [minimum]
            if isinstance(minimum, str)
            else [minimum[name] for name in hosts if name in minimum]
        )
        return max([_FLOOR, *map(self._numeric, versions)])

    @staticmethod
    def _numeric(version: str) -> tuple[int, ...]:
        if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
            msg = f"invalid mcp-proxy minimum: {version}"
            raise ValueError(msg)
        return tuple(map(int, version.split(".")))


class _Caller(BaseModel, frozen=True):
    session_id: str
    agent_id: str


class _Reply(BaseModel, frozen=True):
    caller: _Caller = Field(
        validation_alias=AliasPath("hookSpecificOutput", "updatedInput", "_caller")
    )

    @classmethod
    def probe(cls, host: str, session: str) -> str:
        """Use the live worker's PID as the simulated harness run."""
        pid = str(os.getpid())
        # Both profiles use the proxy's Claude environment adapter. The Devin
        # launcher supplies these variables, not a DEVIN_SESSION_ID variable.
        prefix = "CLAUDE" if host == "devin" else host.upper()
        key = "CLAUDE_CODE_SESSION_ID" if prefix == "CLAUDE" else f"{prefix}_SESSION_ID"
        env = {**os.environ, key: session, f"{prefix}_PID": pid}
        payload: dict[str, object] = {
            "session_id": session,
            "cwd": str(Path.cwd()),
            "hook_event_name": "PreToolUse",
            "tool_name": "mcp__tty__who",
            "tool_input": {},
        }
        command = cls._command(host, prefix)
        run = ProcessRun(command, timeout=10, stdin=json.dumps(payload), env=env)
        try:
            observed = cls.model_validate_json(run.require_text()).caller
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            msg = "no-bridge: attribution failed; check biff daemon status and profile"
            raise ValueError(msg) from exc
        if observed != _Caller(session_id=session, agent_id=pid):
            msg = f"{host} attribution mismatch: unexpected session or agent"
            raise ValueError(msg)
        return observed.model_dump_json()

    @staticmethod
    def _command(host: str, prefix: str) -> tuple[str, ...]:
        return (
            "mcp-proxy",
            "--config",
            "devin" if host == "devin" else "biff",
            "--profile-version",
            "1",
            "--hook",
            "pre-tool-stamp" if prefix == "CLAUDE" else f"{host}-pre-tool-stamp",
        )


@dataclass(frozen=True, slots=True)
class BridgePlan:
    """Keep the selected hosts and their shared proxy requirements together."""

    bridges: tuple[str, ...]
    devin_cloud: bool
    _policy: _Policy

    @classmethod
    def resolve(cls, selected: tuple[str, ...]) -> Self:
        """Select bridges using only the policy shipped with the CLI."""
        resource = Path(__file__).with_name("bridge_policy.json")
        try:
            policy = _Policy.model_validate_json(resource.read_bytes())
        except ValidationError:
            msg = "incompatible-schema: invalid packaged bridge policy"
            raise RuntimeError(msg) from None
        hosts = tuple(filter(policy.needs_bridge, selected))
        return cls(hosts, policy.devin_cloud, policy)

    def preflight(self) -> None:
        """Validate the profile and installed binary before any provisioning."""
        if not self.bridges:
            return
        for host in self.bridges:
            self._policy.check_profile("devin" if host == "devin" else "biff")
        floor = self._policy.floor(self.bridges)
        if shutil.which("mcp-proxy"):
            self._check_version(floor, online=not self._policy.offline)
        elif self._policy.offline:
            msg = "no-bridge: install mcp-proxy before running offline"
            raise ValueError(msg)
        else:
            ProxyInstaller.preflight()

    @staticmethod
    def _installed_version() -> tuple[int, ...]:
        run = ProcessRun(("mcp-proxy", "--version"), timeout=5, stdin="")
        try:
            result = run.capture_text()
            result.check_returncode()
            output = result.stdout.strip()
        except (OSError, subprocess.SubprocessError, UnicodeError) as exc:
            msg = "no-bridge: check mcp-proxy --version and PATH"
            raise ValueError(msg) from exc
        if output == "mcp-proxy dev":
            return _FLOOR
        match = re.fullmatch(r"mcp-proxy v?([0-9]+)\.([0-9]+)\.([0-9]+)", output)
        return tuple(map(int, match.groups())) if match else ()

    @staticmethod
    def _check_version(floor: tuple[int, ...], *, online: bool = False) -> None:
        if BridgePlan._installed_version() < floor:
            minimum = ".".join(map(str, floor))
            msg = (
                f"proxy-too-old: install mcp-proxy >= {minimum} with profile version 1"
            )
            if online and floor == _FLOOR:
                raise OutdatedProxyError(msg)
            raise ValueError(msg)

    def verify(self) -> None:
        """Verify the provisioned command and two independent concurrent callers."""
        if not self.bridges:
            return
        self._check_version(self._policy.floor(self.bridges))
        # Separate executors guarantee distinct live PIDs even for fast replies.
        context = get_context("spawn")
        with (
            ProcessPoolExecutor(max_workers=1, mp_context=context) as first,
            ProcessPoolExecutor(max_workers=1, mp_context=context) as second,
        ):
            for host in self.bridges:
                left = first.submit(_Reply.probe, host, str(uuid4()))
                right = second.submit(_Reply.probe, host, str(uuid4()))
                replies = left.result(), right.result()
                if not sys.stdout.isatty():
                    typer.echo(f"{host} attribution: {' '.join(replies)}")
