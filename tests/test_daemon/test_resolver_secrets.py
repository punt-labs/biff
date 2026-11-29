"""A configuration failure biffd reports names the place and the reason, no value."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING, Final

import pytest

from biff.daemon.resolver import DiskResolver, ResolveError
from biff.frame_client import Hello

if TYPE_CHECKING:
    from pathlib import Path

_SECRET: Final = "SECRETTOKEN123"

# Each is a config.yaml a person could write while a token was in reach.
_BAD_CONFIGS: Final = {
    "yaml-syntax": f"relay:\n  token: {_SECRET}: oops\n",
    "url-not-a-string": f"relay:\n  url: [{_SECRET}]\n",
    "unknown-type": f"relay:\n  type: {_SECRET}\n",
    "unknown-key": f"relay:\n  {_SECRET}: x\n",
}


def _hello(repo: Path) -> Hello:
    return Hello(
        mac="0" * 64, client="cli", session_id="s-config", cwd=str(repo), user="kai"
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "work" / "repo"
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)  # noqa: S603, S607
    (path / ".punt-labs" / "biff").mkdir(parents=True)
    return path


_GLYPHS: Final = "ΩΨΞΦ"  # not in any message PyYAML words

# Malformed files that carry the secret where a parser quotes it back: an alias,
# a tag, an escape, a key, a scalar, a directive, a control character.
_FUZZ: Final = [
    f"token: *{_SECRET}\n",
    f"token: !{_SECRET} x\n",
    f"token: !!{_SECRET} x\n",
    f"token: !<{_SECRET}> x\n",
    f'token: "{_SECRET}\\q"\n',
    f'token: "{_SECRET}\\xS1"\n',
    f'token: "{_SECRET}\\u00zz"\n',
    f'token: "{_GLYPHS}\\{_GLYPHS[0]}"\n',
    f'token: "{_SECRET}\n',
    f"token: '{_SECRET}\n",
    f"token: [{_SECRET}\n",
    f"token: {{{_SECRET}\n",
    f"token: [{_SECRET}}}\n",
    f"token: {{{_SECRET}: [}}\n",
    f"\t{_SECRET}: x\n",
    f"{_SECRET}: {_SECRET}: {_SECRET}\n",
    f"a: b: c: {_SECRET}\n",
    f"- {{{_SECRET}\n- x\n",
    f"? {_SECRET}\n: x\n? [\n",
    f"token: &{_SECRET} &{_SECRET} x\n",
    f"token: [a, b\n  {{{_SECRET}}}: ]\n",
    "%YAML 9.9\n---\nx: 1\n",
    f"token: >\n {_SECRET}\n\tbad: [\n",
    f"token: {_SECRET}\x00{_GLYPHS}\n",
    f"token: {_SECRET}\x07\n",
    f"key: {_GLYPHS}\n\t- {_SECRET}\n",
    f"*{_SECRET}\n",
    f"&{_SECRET} *{_SECRET}x\n",
]


def _echoed(text: str) -> list[str]:
    """Return the pieces of the secret, and every glyph of the odd ones, in *text*."""
    windows = [_SECRET[i : i + 3] for i in range(len(_SECRET) - 2)]
    return [w for w in windows if w in text] + [g for g in _GLYPHS if g in text]


@pytest.mark.parametrize("index", range(len(_FUZZ)))
async def test_no_malformed_config_echoes_any_part_of_the_secret(
    index: int, repo: Path
) -> None:
    (repo / ".punt-labs" / "biff" / "config.yaml").write_text(_FUZZ[index])

    with pytest.raises(ResolveError) as refused:
        await DiskResolver().resolve(_hello(repo))

    assert _echoed(str(refused.value)) == []


@pytest.mark.parametrize("name", list(_BAD_CONFIGS))
async def test_a_bad_config_is_refused_without_the_value_it_holds(
    name: str, repo: Path
) -> None:
    (repo / ".punt-labs" / "biff" / "config.yaml").write_text(_BAD_CONFIGS[name])

    with pytest.raises(ResolveError) as refused:
        await DiskResolver().resolve(_hello(repo))

    assert (_SECRET in str(refused.value), "config.yaml" in str(refused.value)) == (
        False,
        True,
    )
