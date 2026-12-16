"""A configuration or marker file biff may not read is said, never read as absent."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from biff.cli.runtime import CliInvocation
from biff.commands import doctor
from biff.commands.checkout_deployments import GitCheckoutDeployments
from biff.commands.enablement import RepoEnablement
from biff.wire.config import load_yaml_config, load_yaml_local
from biff.wire.config_error import ConfigFileError
from biff.wire.marker_paths import Scope
from tests.test_enablement import _make_repo

Loader = Callable[[Path], dict[str, object]]


@pytest.fixture
def biff_dir(tmp_path: Path) -> Iterator[Path]:
    """Return ``.punt-labs/biff`` with config files, readable until a test chmods."""
    if os.geteuid() == 0:
        pytest.skip("root reads any directory")
    directory = tmp_path / ".punt-labs" / "biff"
    directory.mkdir(parents=True)
    (directory / "config.yaml").write_text("poll_interval: 60\n")
    (directory / "config.local.yaml").write_text("poll_interval: 30\n")
    yield directory
    directory.chmod(0o700)
    for name in ("config.yaml", "config.local.yaml"):
        (directory / name).chmod(0o600)


@pytest.mark.parametrize("loader", [load_yaml_config, load_yaml_local])
def test_a_config_directory_biff_cannot_search_is_named(
    biff_dir: Path, loader: Loader
) -> None:
    biff_dir.chmod(0)

    with pytest.raises(ConfigFileError, match=str(biff_dir)):
        loader(biff_dir.parents[1])


@pytest.mark.parametrize(
    ("loader", "name"),
    [(load_yaml_config, "config.yaml"), (load_yaml_local, "config.local.yaml")],
)
def test_a_config_file_biff_cannot_read_is_named(
    biff_dir: Path, loader: Loader, name: str
) -> None:
    (biff_dir / name).chmod(0)

    with pytest.raises(ConfigFileError, match=name):
        loader(biff_dir.parents[1])


def test_a_malformed_local_config_names_the_file(biff_dir: Path) -> None:
    (biff_dir / "config.local.yaml").write_text("key: [unclosed\n")

    with pytest.raises(ConfigFileError, match=r"config\.local\.yaml"):
        load_yaml_local(biff_dir.parents[1])


def test_a_local_disable_names_a_shared_marker_it_cannot_read(tmp_path: Path) -> None:
    if os.geteuid() == 0:
        pytest.skip("root reads any directory")
    repo = _make_repo(tmp_path)
    plugins = CliInvocation.plugin_registry()
    RepoEnablement(repo, plugins, Scope.PROJECT).enable()
    shared = repo / ".punt-labs" / "biff"
    shared.chmod(0)
    try:
        with pytest.raises(PermissionError, match=str(shared)):
            RepoEnablement(repo, plugins, Scope.LOCAL).disable()
    finally:
        shared.chmod(0o700)


def test_doctor_names_a_config_directory_it_cannot_read(
    biff_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(doctor, "find_git_root", lambda: biff_dir.parents[1])
    biff_dir.chmod(0)

    result = doctor._check_biff_file(GitCheckoutDeployments())

    assert (result.passed, result.required, str(biff_dir) in result.message) == (
        False,
        True,
        True,
    )
