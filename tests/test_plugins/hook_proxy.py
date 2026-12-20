"""Install a test proxy that forwards stdin directly to the daemon operation."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def proxy_path(home: Path) -> str:
    """Return a PATH with a local hook dispatcher ahead of any installed proxy."""
    directory = home / "bin"
    directory.mkdir(exist_ok=True, parents=True)
    proxy = directory / "mcp-proxy"
    proxy.write_text(
        f"#!{sys.executable}\n"
        "import asyncio, json, os, sys\n"
        "from biff.claude_code.daemon_hooks import run_hook\n"
        "assert len(sys.argv) == 7\n"
        "assert sys.argv[1:3] == ['--config', 'biff']\n"
        "assert sys.argv[3:6] == ['--profile-version', '1', '--hook']\n"
        "if sys.argv[6] == 'session-end':\n"
        "    from punt_observe.logging import Role\n"
        "    from biff.wire.logging_config import configure_logging\n"
        "    configure_logging(Role.WORKER)\n"
        "data = json.load(sys.stdin)\n"
        "data['claude_pid'] = os.getenv('CLAUDE_PID', '')\n"
        "sys.stdout.write(asyncio.run(run_hook(sys.argv[6], data)))\n"
    )
    proxy.chmod(0o755)
    return f"{directory}{os.pathsep}{os.environ['PATH']}"
