"""A concept page is found by the aliases in its frontmatter, through a map cached per vault directory."""

import os
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure


@pytest.fixture
def structure(tmp_path: Path) -> WikiStructure:
    structure = WikiStructure(tmp_path)
    structure.ensure_structure()
    return structure


def _page(structure: WikiStructure, name: str, frontmatter: str) -> Path:
    path = structure.get_concept_file_path(name)
    path.write_text(f"---\n{frontmatter}\n---\n## Compiled Truth\nbody\n", encoding="utf-8")
    return path


def test_a_page_is_found_by_each_alias_of_a_list_whatever_its_case_or_suffix(structure: WikiStructure) -> None:
    page = _page(structure, "zebra", "aliases:\n  - Plains Zebra\n  - Equus Quagga")

    assert structure.resolve_alias_file_path("plains zebra") == page
    assert structure.resolve_alias_file_path("EQUUS QUAGGA.md") == page


def test_a_comma_separated_alias_string_names_every_alias(structure: WikiStructure) -> None:
    page = _page(structure, "zebra", "aliases: Plains Zebra, Equus Quagga, ")

    assert structure.resolve_alias_file_path("equus quagga") == page
    assert structure.resolve_alias_file_path("plains zebra") == page


def test_blank_aliases_name_nothing(structure: WikiStructure) -> None:
    page = _page(structure, "zebra", "aliases:\n  - ''\n  - '  '\n  - Quagga")

    assert structure.resolve_alias_file_path("") is None
    assert structure.resolve_alias_file_path("  ") is None
    assert structure.resolve_alias_file_path("quagga") == page


def test_a_name_that_is_nobodys_alias_resolves_to_nothing(structure: WikiStructure) -> None:
    _page(structure, "zebra", "aliases:\n  - Quagga")

    assert structure.resolve_alias_file_path("giraffe") is None


def test_a_vault_without_aliases_resolves_nothing(structure: WikiStructure) -> None:
    _page(structure, "zebra", "title: Zebra")

    assert structure.resolve_alias_file_path("zebra") is None


def test_a_missing_concepts_directory_resolves_nothing(tmp_path: Path) -> None:
    assert WikiStructure(tmp_path / "absent").resolve_alias_file_path("quagga") is None


def test_a_second_structure_on_the_same_directory_reuses_the_map_until_the_directory_changes(
    structure: WikiStructure,
) -> None:
    page = _page(structure, "zebra", "aliases:\n  - Quagga")
    assert structure.resolve_alias_file_path("quagga") == page
    mtime = structure.concepts_dir.stat().st_mtime

    page.write_text("---\naliases:\n  - Renamed\n---\nbody\n", encoding="utf-8")
    assert WikiStructure(structure.base_dir).resolve_alias_file_path("quagga") == page

    os.utime(structure.concepts_dir, (mtime + 10, mtime + 10))
    rebuilt = WikiStructure(structure.base_dir)
    assert rebuilt.resolve_alias_file_path("renamed") == page
    assert rebuilt.resolve_alias_file_path("quagga") is None


def test_invalidating_the_cache_makes_the_next_lookup_read_the_pages_again(structure: WikiStructure) -> None:
    page = _page(structure, "zebra", "aliases:\n  - Quagga")
    assert structure.resolve_alias_file_path("quagga") == page

    page.write_text("---\naliases:\n  - Renamed\n---\nbody\n", encoding="utf-8")
    structure.invalidate_alias_cache()

    assert structure.resolve_alias_file_path("renamed") == page
    assert structure.resolve_alias_file_path("quagga") is None


def test_a_page_that_cannot_be_read_is_skipped(structure: WikiStructure) -> None:
    broken = _page(structure, "broken", "aliases:\n  - Ghost")
    good = _page(structure, "zebra", "aliases:\n  - Quagga")
    broken.chmod(0)

    try:
        assert structure.resolve_alias_file_path("quagga") == good
        assert structure.resolve_alias_file_path("ghost") is None
    finally:
        broken.chmod(0o644)
