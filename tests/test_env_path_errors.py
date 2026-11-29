"""A path-valued relay variable that holds a secret is refused by name only."""

from __future__ import annotations

from pathlib import Path
from typing import Final

import pytest

from biff.config import resolve_relay_config

_SECRET: Final = "SUAQZXJ7WKVPM9R"


@pytest.mark.parametrize(
    "variable", ["BIFF_RELAY_NKEYS_SEED", "BIFF_RELAY_USER_CREDENTIALS"]
)
def test_a_secret_where_a_path_belongs_is_refused_naming_only_the_variable(
    variable: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".git").mkdir()
    monkeypatch.setenv("BIFF_RELAY_URL", "tls://relay.example:4222")
    monkeypatch.setenv(variable, _SECRET)

    with pytest.raises(SystemExit) as refused:
        resolve_relay_config(tmp_path)

    said = str(refused.value)
    assert (variable in said, any(_SECRET[i : i + 3] in said for i in range(12))) == (
        True,
        False,
    )
