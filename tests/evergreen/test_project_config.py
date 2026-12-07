# -*- encoding: utf-8 -*-
"""Tests for evergreen.project_config."""

from __future__ import annotations

from pathlib import Path
from typing import Dict

import pytest
import yaml

import evergreen.project_config as under_test


def write_project_config(root: Path, files: Dict[str, str]) -> Path:
    """
    Write a synthetic project configuration plus its included files.

    :param root: Directory to write into.
    :param files: Mapping of file names to contents.
    :return: Path to the project configuration file.
    """
    include = "\n".join(
        f"  - filename: {(root / name).as_posix()}" for name in files if name != "project.yml"
    )
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    config = root / "project.yml"
    config.write_text(f"include:\n{include}\n", encoding="utf-8")
    return config


@pytest.fixture(autouse=True)
def clear_seed_cache():
    """Clear the seed-table cache so tests do not share state."""
    under_test._seed_tables.cache_clear()
    yield
    under_test._seed_tables.cache_clear()


class TestIterIncludeFiles(object):
    def test_yields_included_files_in_order(self, tmp_path: Path):
        config = write_project_config(
            tmp_path,
            {
                "a.yml": "variables: []\n",
                "b.yml": "variables: []\n",
            },
        )
        files = list(under_test.iter_include_files(config))
        assert files == [tmp_path / "a.yml", tmp_path / "b.yml"]

    def test_missing_include_raises(self, tmp_path: Path):
        config = tmp_path / "project.yml"
        config.write_text("include:\n  - filename: does/not/exist.yml\n", encoding="utf-8")
        with pytest.raises(FileNotFoundError):
            list(under_test.iter_include_files(config))

    def test_non_list_include_raises(self, tmp_path: Path):
        config = tmp_path / "project.yml"
        config.write_text("include: [\n", encoding="utf-8")
        with pytest.raises(yaml.YAMLError):
            list(under_test.iter_include_files(config))

    def test_empty_include_yields_nothing(self, tmp_path: Path):
        config = tmp_path / "project.yml"
        config.write_text("stepback: true\n", encoding="utf-8")
        assert list(under_test.iter_include_files(config)) == []


class TestLoadIncludedFile(object):
    def test_anchor_from_earlier_include_resolves(self, tmp_path: Path):
        config = write_project_config(
            tmp_path,
            {
                "first.yml": "variables:\n  - &template\n    priority: 5\n",
                "second.yml": "tasks:\n  - <<: *template\n    name: my_task\n",
            },
        )
        doc = under_test.load_included_file(tmp_path / "second.yml", config)
        assert doc["tasks"][0]["priority"] == 5
        assert doc["tasks"][0]["name"] == "my_task"

    def test_own_definition_shadows_earlier_include(self, tmp_path: Path):
        config = write_project_config(
            tmp_path,
            {
                "first.yml": "variables:\n  - &template\n    priority: 5\n",
                "second.yml": "variables:\n  - &template\n    priority: 9\n"
                "tasks:\n  - <<: *template\n    name: my_task\n",
                "third.yml": "tasks:\n  - <<: *template\n    name: other_task\n",
            },
        )
        doc = under_test.load_included_file(tmp_path / "second.yml", config)
        # The file's own definition wins for its own references...
        assert doc["tasks"][0]["priority"] == 9
        # ...and the shadowing definition is what later files see.
        doc = under_test.load_included_file(tmp_path / "third.yml", config)
        assert doc["tasks"][0]["priority"] == 9

    def test_self_contained_file_loads(self, tmp_path: Path):
        config = write_project_config(
            tmp_path,
            {
                "only.yml": "variables:\n  - &template\n    priority: 5\n"
                "tasks:\n  - <<: *template\n    name: my_task\n"
            },
        )
        doc = under_test.load_included_file(tmp_path / "only.yml", config)
        assert doc["tasks"][0]["priority"] == 5

    def test_undefined_alias_raises(self, tmp_path: Path):
        config = write_project_config(
            tmp_path,
            {"first.yml": "tasks:\n  - <<: *undefined_template\n    name: my_task\n"},
        )
        with pytest.raises(yaml.composer.ComposerError):
            under_test.load_included_file(tmp_path / "first.yml", config)

    def test_file_not_in_include_list_raises(self, tmp_path: Path):
        config = write_project_config(tmp_path, {"first.yml": "variables: []\n"})
        orphan = tmp_path / "orphan.yml"
        orphan.write_text("variables: []\n", encoding="utf-8")
        with pytest.raises(ValueError):
            under_test.load_included_file(orphan, config)

    def test_returns_a_fresh_object_every_call(self, tmp_path: Path):
        config = write_project_config(tmp_path, {"first.yml": "variables: []\n"})
        first = under_test.load_included_file(tmp_path / "first.yml", config)
        second = under_test.load_included_file(tmp_path / "first.yml", config)
        assert first is not second
        first["variables"].append("mutated")
        assert (
            "mutated"
            not in under_test.load_included_file(tmp_path / "first.yml", config)["variables"]
        )


class TestResolveIncludePath(object):
    def test_resolves_absolute_path(self, tmp_path: Path):
        config = write_project_config(tmp_path, {"first.yml": "variables: []\n"})
        assert (
            under_test.resolve_include_path(tmp_path / "first.yml", config)
            == (tmp_path / "first.yml").resolve()
        )

    def test_returns_none_for_unknown_file(self, tmp_path: Path):
        config = write_project_config(tmp_path, {"first.yml": "variables: []\n"})
        assert under_test.resolve_include_path(tmp_path / "orphan.yml", config) is None


def test_cache_is_keyed_by_project_config(tmp_path: Path):
    first_root = tmp_path / "first"
    second_root = tmp_path / "second"
    first_config = write_project_config(
        first_root, {"first.yml": "variables:\n  - &template\n    priority: 5\n"}
    )
    second_config = write_project_config(
        second_root, {"first.yml": "variables:\n  - &template\n    priority: 9\n"}
    )
    assert (
        under_test.load_included_file(first_root / "first.yml", first_config)["variables"][0][
            "priority"
        ]
        == 5
    )
    assert (
        under_test.load_included_file(second_root / "first.yml", second_config)["variables"][0][
            "priority"
        ]
        == 9
    )


class TestBaseDir(object):
    def test_include_paths_relative_to_base_dir(self, tmp_path: Path):
        # Same layout as a real checkout: the project config lists include paths
        # relative to the repository root, not to its own directory.
        (tmp_path / "etc").mkdir()
        (tmp_path / "etc" / "components").mkdir()
        (tmp_path / "etc" / "components" / "first.yml").write_text(
            "variables:\n  - &template\n    priority: 5\n", encoding="utf-8"
        )
        (tmp_path / "etc" / "components" / "second.yml").write_text(
            "tasks:\n  - <<: *template\n    name: my_task\n", encoding="utf-8"
        )
        config = tmp_path / "etc" / "project.yml"
        config.write_text(
            "include:\n"
            "  - filename: etc/components/first.yml\n"
            "  - filename: etc/components/second.yml\n",
            encoding="utf-8",
        )
        doc = under_test.load_included_file(
            tmp_path / "etc" / "components" / "second.yml", config, base_dir=tmp_path
        )
        assert doc["tasks"][0]["priority"] == 5
