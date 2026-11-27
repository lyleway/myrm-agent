"""Where the vault keeps each kind of page, and how a page name is found in the vault or in shared directories."""

from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure


@pytest.fixture
def shared(tmp_path: Path) -> Path:
    return tmp_path / "shared"


@pytest.fixture
def structure(tmp_path: Path, shared: Path) -> WikiStructure:
    structure = WikiStructure(tmp_path / "vault", public_dirs=[shared])
    structure.ensure_structure()
    return structure


def test_each_kind_of_page_has_its_own_directory(structure: WikiStructure) -> None:
    assert structure.get_inbox_file_path("item.md") == structure.inbox_dir / "item.md"
    assert structure.get_template_file_path("report/weekly") == structure.templates_dir / "report" / "weekly.md"
    assert structure.get_template_file_path("report/weekly").parent.is_dir()


def test_a_file_at_the_root_of_a_shared_directory_is_found_by_its_path(structure: WikiStructure, shared: Path) -> None:
    (shared / "extra").mkdir(parents=True)
    (shared / "extra" / "page.md").write_text("shared page", encoding="utf-8")

    assert structure.resolve_concept_file_path("extra/page.md") == shared / "extra" / "page.md"
    assert structure.resolve_concept_file_path("extra/absent.md") is None


def test_a_shared_directory_that_cannot_be_read_is_skipped(structure: WikiStructure, shared: Path) -> None:
    (shared / "wiki" / "concepts").mkdir(parents=True)
    (shared / "wiki" / "concepts" / "zebra.md").write_text("shared page", encoding="utf-8")
    local = structure.get_concept_file_path("giraffe")
    local.write_text("local page", encoding="utf-8")
    shared.chmod(0)

    try:
        assert structure.resolve_concept_file_path("zebra") is None
        assert structure.list_concepts() == [local]
    finally:
        shared.chmod(0o755)
