"""The search configuration file: what is read from it, and what a broken file leaves of it."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
import yaml

from myrm_agent_harness.agent.meta_tools.skills.search.config_loader import ConfigLoader, _safe_loader

_EMPTY = {"english": {}, "chinese": {}, "generic": {}, "typos": {}}


def _load(tmp_path: Path, body: str) -> dict[str, dict[str, object]]:
    config = tmp_path / "synonyms.yaml"
    config.write_text(body, encoding="utf-8")
    return dict(ConfigLoader.load_synonyms(config))


def test_the_four_sections_are_read(tmp_path: Path) -> None:
    loaded = _load(
        tmp_path,
        "english:\n  db: [database]\nchinese:\n  订单: [订单, order]\ngeneric:\n  查询: [search]\ntypos:\n  databse: database\n",
    )
    assert loaded == {
        "english": {"db": ["database"]},
        "chinese": {"订单": ["订单", "order"]},
        "generic": {"查询": ["search"]},
        "typos": {"databse": "database"},
    }


def test_a_missing_section_is_empty(tmp_path: Path) -> None:
    assert _load(tmp_path, "english:\n  db: [database]\n") == {**_EMPTY, "english": {"db": ["database"]}}


def test_a_section_with_no_entries_is_empty_not_an_error(tmp_path: Path) -> None:
    assert _load(tmp_path, "english:\nchinese:\ngeneric:\ntypos:\n") == _EMPTY


@pytest.mark.parametrize(
    "body",
    [
        "english:\n  db: [1, 2]\n",
        "english:\n  db: 3\n",
        "english:\n  db: database\n",
        "english:\n  7: [seven]\n",
        "english:\n  db: [database, [nested]]\n",
    ],
)
def test_an_entry_that_is_not_a_list_of_texts_is_left_out(
    tmp_path: Path, body: str, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        loaded = _load(tmp_path, body)
    assert loaded["english"] == {}
    assert any("ignoring it" in record.message for record in caplog.records)


def test_the_good_entries_of_a_section_survive_a_bad_one(tmp_path: Path) -> None:
    assert _load(tmp_path, "english:\n  db: [database]\n  bad: [1]\n  js: [javascript]\n")["english"] == {
        "db": ["database"],
        "js": ["javascript"],
    }


def test_a_typo_must_map_to_one_text(tmp_path: Path) -> None:
    assert _load(tmp_path, "typos:\n  databse: database\n  bad: [a, b]\n  3: three\n")["typos"] == {
        "databse": "database"
    }


@pytest.mark.parametrize("body", ["english: [a, b]\n", "just text\n", "- a\n- b\n", ""])
def test_a_file_of_the_wrong_shape_loads_as_empty(tmp_path: Path, body: str) -> None:
    assert _load(tmp_path, body) == _EMPTY


def test_a_file_that_is_not_yaml_loads_as_empty(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.ERROR):
        assert _load(tmp_path, "english: [unclosed\n") == _EMPTY
    assert any("Failed to load synonym config" in record.message for record in caplog.records)


@pytest.mark.parametrize("libyaml", [True, False], ids=["libyaml", "pure_python"])
@pytest.mark.parametrize(
    "tag",
    ['!!python/object/apply:os.mkdir ["{created}"]', "!!python/name:os.getcwd"],
    ids=["call", "name"],
)
def test_a_python_tag_is_refused_and_nothing_runs(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch, libyaml: bool, tag: str
) -> None:
    """The file is data: a tag that reaches into Python is refused, whichever YAML parser reads it."""
    if not libyaml:
        monkeypatch.delattr(yaml, "CSafeLoader", raising=False)
    created = tmp_path / "created_by_the_file"
    with caplog.at_level(logging.ERROR):
        assert _load(tmp_path, f"english: {tag.format(created=created)}\n") == _EMPTY
    assert not created.exists()
    assert any("Failed to load synonym config" in record.message for record in caplog.records)


@pytest.mark.skipif(not hasattr(yaml, "CSafeLoader"), reason="this PyYAML build has no libyaml")
def test_the_libyaml_parser_is_used_when_the_build_has_it() -> None:
    """28 ms against 3 ms for the vocabulary, paid by every search engine that is built."""
    assert _safe_loader() is yaml.CSafeLoader


def test_a_file_that_is_not_text_loads_as_empty(tmp_path: Path) -> None:
    config = tmp_path / "synonyms.yaml"
    config.write_bytes(b"\xff\xfe\x00bad")
    assert ConfigLoader.load_synonyms(config) == _EMPTY


def test_a_missing_file_loads_as_empty(tmp_path: Path) -> None:
    assert ConfigLoader.load_synonyms(tmp_path / "absent.yaml") == _EMPTY
