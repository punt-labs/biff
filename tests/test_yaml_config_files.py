"""The repo's YAML config files are read and written under ``.punt-labs/biff``."""

from __future__ import annotations

from typing import TYPE_CHECKING

from biff.commands.yaml_config_files import YamlConfigFiles

if TYPE_CHECKING:
    from pathlib import Path


def test_absent_files_read_as_empty_mappings(tmp_path: Path) -> None:
    files = YamlConfigFiles()

    assert files.shared(tmp_path) == {}
    assert files.personal(tmp_path) == {}


def test_saving_local_writes_the_personal_file_and_ignores_it_in_git(
    tmp_path: Path,
) -> None:
    files = YamlConfigFiles()

    files.save(tmp_path, {"poll_interval": 5}, local=True)

    assert files.personal(tmp_path) == {"poll_interval": 5}
    assert files.shared(tmp_path) == {}
    ignore = (tmp_path / ".punt-labs" / "biff" / ".gitignore").read_text()
    assert "config.local.yaml" in ignore


def test_saving_shared_writes_the_committed_file(tmp_path: Path) -> None:
    files = YamlConfigFiles()

    files.save(tmp_path, {"relay": {"type": "demo"}}, local=False)

    assert files.shared(tmp_path) == {"relay": {"type": "demo"}}
    assert files.personal(tmp_path) == {}


def test_a_relay_type_that_does_not_exist_is_refused_with_text() -> None:
    assert isinstance(YamlConfigFiles().relay_section("", "", "bogus"), str)


def test_a_valid_relay_section_is_a_mapping_with_its_type() -> None:
    section = YamlConfigFiles().relay_section("", "", "demo")

    assert section == {"type": "demo"}


def test_saving_creates_the_config_directory_and_names_each_file(
    tmp_path: Path,
) -> None:
    files = YamlConfigFiles()

    files.save(tmp_path, {"a": 1}, local=False)
    files.save(tmp_path, {"b": 2}, local=True)

    names = sorted(p.name for p in (tmp_path / ".punt-labs" / "biff").iterdir())
    assert names == [".gitignore", "config.local.yaml", "config.yaml"]
