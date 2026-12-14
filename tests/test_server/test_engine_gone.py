"""The biff command loads no part of the in-process engine biffd replaced.

``DELETED`` names every module the engine removal deleted.  Two fresh
interpreters report what they load: one that only imports the command line
(``biff.__main__``), and one that also builds the server ``biff mcp`` serves.
Only the second runs the imports that sit inside the server's construction, so
a revived engine module wired in there passes the first and fails the second.
"""

from __future__ import annotations

import json
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path

import pytest

DELETED = frozenset(
    {
        "biff.abandoned_canaries",
        "biff.arrival_handler",
        "biff.directory_kqueue",
        "biff.local_watch",
        "biff.session_lock",
        "biff.server.channel_arrivals",
        "biff.server.channel_check_sub",
        "biff.server.hook_activity",
        "biff.server.poller_health",
        "biff.server.poller_supervisor",
        "biff.server.wake",
        "biff.server.tools._descriptions",
        "biff.server.tools._session",
        "biff.server.tools._tasks",
        "biff.server.tools.channel_ack",
        "biff.server.tools.finger",
        "biff.server.tools.last",
        "biff.server.tools.mesg",
        "biff.server.tools.messaging",
        "biff.server.tools.plan",
        "biff.server.tools.talk",
        "biff.server.tools.tty",
        "biff.server.tools.wall",
        "biff.server.tools.who",
    }
)

# Everything under biff.server.tools that exists, and so may load.
TOOLS = frozenset(
    {
        "biff.server.tools",
        "biff.server.tools.biff_relay",
        "biff.server.tools.biff_toggle",
        "biff.server.tools.poll_config",
    }
)

_REPORT = "print(json.dumps(sorted(sys.modules)))"

# ``biff mcp`` is ``McpServerOptions.mcp``: parse options, then
# ``McpServerOptions.create_server``, then serve over stdio.  The script runs the
# construction and stops short of serving, so nothing connects to biffd.
_SCENARIOS = {
    "import": f"import json, sys; import biff.__main__; {_REPORT}",
    "build": (
        "import json, sys\n"
        "import biff.__main__\n"
        "from biff._cli_runtime import CliInvocation\n"
        "from biff.cli_display import status_display\n"
        "from biff.server.entrypoints import McpServerOptions\n"
        "from biff.yaml_config_files import YamlConfigFiles\n"
        "McpServerOptions(user='rmh').create_server(\n"
        "    CliInvocation.repo_toggle(), YamlConfigFiles(), status_display()\n"
        ")\n"
        f"{_REPORT}\n"
    ),
}


def _loaded_by(script: str) -> frozenset[str]:
    # A fresh interpreter: this test process has imported the engine already.
    stdout = subprocess.run(
        [sys.executable, "-"],
        input=script,
        capture_output=True,
        text=True,
        check=True,
        cwd=Path(__file__).resolve().parents[2],
    ).stdout
    return frozenset(json.loads(stdout.splitlines()[-1]))


@pytest.fixture(scope="module")
def runs() -> dict[str, frozenset[str]]:
    """Each scenario's loaded modules, one interpreter per scenario."""
    return {name: _loaded_by(script) for name, script in _SCENARIOS.items()}


@pytest.fixture(params=sorted(_SCENARIOS))
def loaded(
    request: pytest.FixtureRequest, runs: dict[str, frozenset[str]]
) -> frozenset[str]:
    return runs[str(request.param)]


def _tool_modules(modules: frozenset[str]) -> frozenset[str]:
    return frozenset(name for name in modules if name.startswith("biff.server.tools"))


def test_the_biff_command_loads_no_deleted_module(loaded: frozenset[str]) -> None:
    assert sorted(DELETED & loaded) == []


def test_only_existing_tool_modules_load(loaded: frozenset[str]) -> None:
    assert sorted(_tool_modules(loaded) - TOOLS) == []


def test_building_the_server_loads_every_existing_tool_module(
    runs: dict[str, frozenset[str]],
) -> None:
    assert _tool_modules(runs["build"]) == TOOLS


@pytest.mark.parametrize("name", sorted(DELETED))
def test_no_deleted_module_can_be_imported(name: str) -> None:
    assert find_spec(name) is None
