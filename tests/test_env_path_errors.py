"""A path-valued relay variable that holds a secret is refused by name only."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Final

import pytest

from biff.wire.config import resolve_relay_config

_HIDDEN: Final = "SUAQZXJ7WKVPM9R"


@pytest.mark.parametrize(
    "variable", ["BIFF_RELAY_NKEYS_SEED", "BIFF_RELAY_USER_CREDENTIALS"]
)
def test_a_secret_where_a_path_belongs_is_refused_naming_only_the_variable(
    variable: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".git").mkdir()
    monkeypatch.setenv("BIFF_RELAY_URL", "tls://relay.example:4222")
    monkeypatch.setenv(variable, _HIDDEN)

    with pytest.raises(SystemExit) as refused:
        resolve_relay_config(tmp_path)

    said = str(refused.value)
    assert (variable in said, any(_HIDDEN[i : i + 3] in said for i in range(12))) == (
        True,
        False,
    )


@pytest.mark.skipif(os.geteuid() == 0, reason="root can search every directory")
def test_a_credentials_file_in_an_unsearchable_directory_is_a_permission_problem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".git").mkdir()
    locked = tmp_path / "locked"
    locked.mkdir()
    creds = locked / "user.creds"
    creds.write_text("jwt")
    locked.chmod(0)
    monkeypatch.setenv("BIFF_RELAY_URL", "tls://relay.example:4222")
    monkeypatch.setenv("BIFF_RELAY_USER_CREDENTIALS", str(creds))

    try:
        with pytest.raises(SystemExit) as refused:
            resolve_relay_config(tmp_path)
    finally:
        locked.chmod(0o700)

    said = str(refused.value)
    assert (
        "BIFF_RELAY_USER_CREDENTIALS" in said,
        "permission" in said,
        str(creds) in said,
    ) == (True, True, False)
