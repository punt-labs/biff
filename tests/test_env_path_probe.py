"""A credentials file's contents used as the variable's value never reach the output.

``BIFF_RELAY_USER_CREDENTIALS="$(cat x.creds)"`` puts a JWT where a path belongs.
One path component over 255 bytes makes the probe of that path fail with an
``OSError`` whose text holds the whole value; no entry point may print any of it.
"""

from __future__ import annotations

import os
import subprocess
import sys
from typing import TYPE_CHECKING, Final

import pytest
from typer.testing import CliRunner

from biff.__main__ import app

if TYPE_CHECKING:
    from pathlib import Path

_BODY: Final = "".join(chr(97 + (i * 7 + i // 5) % 26) for i in range(300))
_VALUE: Final = (
    f"-----BEGIN NATS USER JWT-----\n{_BODY}\n------END NATS USER JWT------\n"
)
_VARIABLES: Final = ["BIFF_RELAY_USER_CREDENTIALS", "BIFF_RELAY_NKEYS_SEED"]


def _windows() -> list[str]:
    return [_BODY[i : i + 8] for i in range(0, len(_BODY) - 8, 3)]


def _repo(path: Path) -> Path:
    subprocess.run(["git", "init", "-q", str(path)], check=True)  # noqa: S603, S607
    return path


def _shown(text: str) -> list[str]:
    return [w for w in _windows() if w in text]


@pytest.mark.parametrize("variable", _VARIABLES)
@pytest.mark.parametrize("command", ["status", "who"])
def test_a_cli_command_never_prints_a_credential_given_as_a_path(
    command: str, variable: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(_repo(tmp_path))
    monkeypatch.setenv("BIFF_RELAY_URL", "tls://relay.example:4222")
    monkeypatch.setenv(variable, _VALUE)

    result = CliRunner().invoke(app, [command])

    assert (result.exit_code != 0, _shown(result.output + str(result.exception))) == (
        True,
        [],
    )


@pytest.mark.parametrize("variable", _VARIABLES)
def test_biff_mcp_never_prints_a_credential_given_as_a_path(
    variable: str, tmp_path: Path
) -> None:
    repo = _repo(tmp_path)
    env = {k: v for k, v in os.environ.items() if not k.startswith("BIFF_")}
    env |= {
        "HOME": str(tmp_path),
        "PUNT_TELEMETRY": "off",
        "BIFF_RELAY_URL": "tls://relay.example:4222",
        variable: _VALUE,
    }

    done = subprocess.run(
        [sys.executable, "-m", "biff", "mcp", "--user", "kai"],
        env=env,
        cwd=repo,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert (done.returncode != 0, _shown(done.stdout + done.stderr)) == (True, [])
