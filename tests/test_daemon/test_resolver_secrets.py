"""A configuration failure biffd reports names the place and the reason, no value."""

from __future__ import annotations

import logging
import subprocess
from typing import TYPE_CHECKING, Final

import pytest

from biff.daemon.operations.resolver import ResolveError
from biff.daemon.stores import disk_resolver as resolver_module
from biff.daemon.stores.disk_resolver import DiskResolver
from biff.wire.frame_client import Hello

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

# No all-digit triples: diagnostics include pytest's numbered directory.
_HIDDEN: Final = "SECRETTOKEN1Q3"

# Each is a config.yaml a person could write while a token was in reach.
_BAD_CONFIGS: Final = {
    "yaml-syntax": f"relay:\n  token: {_HIDDEN}: oops\n",
    "url-not-a-string": f"relay:\n  url: [{_HIDDEN}]\n",
    "unknown-type": f"relay:\n  type: {_HIDDEN}\n",
    "unknown-key": f"relay:\n  {_HIDDEN}: x\n",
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
    f"token: *{_HIDDEN}\n",
    f"token: !{_HIDDEN} x\n",
    f"token: !!{_HIDDEN} x\n",
    f"token: !<{_HIDDEN}> x\n",
    f'token: "{_HIDDEN}\\q"\n',
    f'token: "{_HIDDEN}\\xS1"\n',
    f'token: "{_HIDDEN}\\u00zz"\n',
    f'token: "{_GLYPHS}\\{_GLYPHS[0]}"\n',
    f'token: "{_HIDDEN}\n',
    f"token: '{_HIDDEN}\n",
    f"token: [{_HIDDEN}\n",
    f"token: {{{_HIDDEN}\n",
    f"token: [{_HIDDEN}}}\n",
    f"token: {{{_HIDDEN}: [}}\n",
    f"\t{_HIDDEN}: x\n",
    f"{_HIDDEN}: {_HIDDEN}: {_HIDDEN}\n",
    f"a: b: c: {_HIDDEN}\n",
    f"- {{{_HIDDEN}\n- x\n",
    f"? {_HIDDEN}\n: x\n? [\n",
    f"token: &{_HIDDEN} &{_HIDDEN} x\n",
    f"token: [a, b\n  {{{_HIDDEN}}}: ]\n",
    "%YAML 9.9\n---\nx: 1\n",
    f"token: >\n {_HIDDEN}\n\tbad: [\n",
    f"token: {_HIDDEN}\x00{_GLYPHS}\n",
    f"token: {_HIDDEN}\x07\n",
    f"key: {_GLYPHS}\n\t- {_HIDDEN}\n",
    f"*{_HIDDEN}\n",
    f"&{_HIDDEN} *{_HIDDEN}x\n",
]


def _echoed(text: str) -> list[str]:
    """Return the pieces of the secret, and every glyph of the odd ones, in *text*."""
    windows = [_HIDDEN[i : i + 3] for i in range(len(_HIDDEN) - 2)]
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

    assert (_HIDDEN in str(refused.value), "config.yaml" in str(refused.value)) == (
        False,
        True,
    )


_Q: Final = "QZXJ7WKVPM9R"

# What PyYAML's type conversions and the loader's own limits raise: ValueError
# and KeyError and AttributeError carry the scalar (sometimes lowercased), and
# a deep list raises RecursionError.  Every one must be refused cleanly.
_CONVERSIONS: Final = [
    f"token: !!int {_Q}\n",
    f"token: !!float {_Q}\n",
    f"token: !!bool {_Q}\n",
    f"token: !!timestamp {_Q}\n",
    f"token: !!binary {_Q}Q\n",
    f"token: !!set {_Q}\n",
    f"token: !!omap {_Q}\n",
    f"token: !!pairs {_Q}\n",
    f"token: !!seq {_Q}\n",
    f"token: !!map {_Q}\n",
    f"token: !!merge {_Q}\n",
    f"token: !!python/object:{_Q} {{}}\n",
    f"token: !!python/name:{_Q} ''\n",
    f"token: !!python/object/apply:{_Q} []\n",
    f"token: !!python/module:{_Q} ''\n",
    f"relay:\n  token: !!int {_Q.lower()}\n",
    f"relay:\n  url: !!float {_Q}\n",
    f"relay:\n  tls_handshake_first: !!bool {_Q}\n",
    f"a: !!int {_Q}\nb: !!bool {_Q}\n",
    f"- !!timestamp {_Q}\n- x\n",
    f"? !!int {_Q}\n: x\n",
    f"{{!!int {_Q}: x}}\n",
    f"[!!bool {_Q}]\n",
    f"x: &a !!int {_Q}\ny: *a\n",
    f"<<: !!int {_Q}\n",
    f"<<: [{_Q}]\n",
    f"<<: {{a: !!bool {_Q}}}\n<<: 1\n",
    "token: " + "[" * 5000 + _Q + "]" * 5000 + "\n",
    "[" * 5000 + f"!!int {_Q}" + "\n",
    "{a: " * 3000 + _Q + "}" * 3000 + "\n",
    f"relay: !!int {_Q}\n",
    f"relay:\n  - !!bool {_Q}\n",
    f"relay:\n  type: !!int {_Q}\n",
    f"relay:\n  auth: !!float {_Q}\n",
    f"relay:\n  auth:\n    token: !!int {_Q}\n    nkeys_seed: x\n",
    f"user: !!int {_Q}\n",
    f"team: !!bool {_Q}\n",
    f"poll_interval: !!timestamp {_Q}\n",
    f"display_name: !!set {_Q}\n",
    f"peers: !!omap {_Q}\n",
    f"key: !!python/object/new:{_Q} []\n",
    f"token: !!int 0x{_Q}\n",
    f"token: !!int 0b{_Q}\n",
    f"token: !!float .{_Q}\n",
]


def _windows(secret: str) -> list[str]:
    """Return the three-character windows of *secret* and of its lowercase form."""
    forms = {secret, secret.lower()}
    return [f[i : i + 3] for f in forms for i in range(len(f) - 2)]


@pytest.mark.parametrize("index", range(len(_CONVERSIONS)))
async def test_a_conversion_or_limit_failure_is_refused_without_the_secret(
    index: int, repo: Path
) -> None:
    (repo / ".punt-labs" / "biff" / "config.yaml").write_text(_CONVERSIONS[index])

    with pytest.raises(ResolveError) as refused:
        await DiskResolver().resolve(_hello(repo))

    said = str(refused.value)
    assert [w for w in _windows(_Q) if w in said] == []


def _loader(failure: BaseException) -> Callable[..., object]:
    def load(*, user_override: str | None, start: Path) -> object:
        del user_override, start
        raise failure

    return load


async def test_a_programming_bug_in_loading_is_logged_by_kind_and_place_only(
    repo: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(
        resolver_module, "load_cli_config", _loader(KeyError(_Q.lower()))
    )

    with (
        caplog.at_level(logging.WARNING, logger="biff.daemon.stores.disk_resolver"),
        pytest.raises(ResolveError),
    ):
        await DiskResolver().resolve(_hello(repo))

    lines = [r for r in caplog.records if r.name == "biff.daemon.stores.disk_resolver"]
    said = "\n".join(f"{r.getMessage()}\n{r.exc_text or ''}" for r in lines)
    assert (
        len(lines),
        lines[0].levelno,
        "KeyError" in said,
        ".py:" in said,
        [w for w in _windows(_Q) if w in said],
    ) == (1, logging.ERROR, True, True, [])


async def test_a_memory_error_in_loading_is_not_turned_into_a_refusal(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(resolver_module, "load_cli_config", _loader(MemoryError()))

    with pytest.raises(MemoryError):
        await DiskResolver().resolve(_hello(repo))
