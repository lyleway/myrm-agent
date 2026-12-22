"""GET /api/v1/wiki/tree and /api/v1/wiki/raw/tree: a folder carries the worst ingest status of what it holds,
nothing is annotated before the first compile, a missing directory lists nothing, and an unreadable page has no status."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from myrm_agent_harness.toolkits.wiki.core.claims_contract import (
    LAST_COMPILE_RAW_HASHES_KEY,
    collect_raw_content_hashes,
    write_wiki_metadata_merge,
)
from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure

from tests.support.wiki_clip_client import build_wiki_client, bypass_loopback_auth, cleanup_wiki_client

_TREE = "/api/v1/wiki/tree"
_RAW_TREE = "/api/v1/wiki/raw/tree"


@dataclass(frozen=True, slots=True)
class _Vault:
    client: TestClient
    structure: WikiStructure


@pytest.fixture
def vault(tmp_path: Path) -> Iterator[_Vault]:
    with bypass_loopback_auth():
        client, _archiver, structure = build_wiki_client(tmp_path)
        try:
            yield _Vault(client, structure)
        finally:
            cleanup_wiki_client(client)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _page(*sources: str) -> str:
    """A concept page whose front matter lists these raw files as its sources."""
    listed = "".join(f"  - {source}\n" for source in sources)
    return f"---\ntype: concept\nsources:\n{listed}---\nBody\n" if sources else "---\ntype: concept\n---\nBody\n"


def _compile_now(structure: WikiStructure) -> None:
    """Record every raw file as compiled, so only a file that changes afterwards counts as stale."""
    write_wiki_metadata_merge(
        structure.get_wiki_metadata_path(),
        {
            "last_compile_time": "2026-01-01T00:00:00+00:00",
            LAST_COMPILE_RAW_HASHES_KEY: collect_raw_content_hashes(structure),
        },
    )


def _statuses(nodes: list[dict[str, object]]) -> dict[str, object]:
    """The ingest status of every node of a tree response, keyed by node id."""
    found: dict[str, object] = {}
    for node in nodes:
        found[str(node["id"])] = node["ingest_status"]
        children = node["children"]
        if isinstance(children, list):
            found.update(_statuses(children))
    return found


def _get_tree(client: TestClient, url: str) -> list[dict[str, object]]:
    response = client.get(url)
    assert response.status_code == 200, response.text
    tree: list[dict[str, object]] = response.json()
    return tree


def _edit_after_compile(structure: WikiStructure, relative_path: str) -> None:
    """Compile the raw files as they are, then change one of them: that file alone is stale."""
    _compile_now(structure)
    (structure.raw_dir / relative_path).write_text("changed after the compile", encoding="utf-8")


def test_a_concept_folder_carries_the_worst_ingest_status_of_its_pages(vault: _Vault) -> None:
    structure = vault.structure
    _write(structure.raw_dir / "settled.md", "settled")
    _write(structure.raw_dir / "edited.md", "before")
    _edit_after_compile(structure, "edited.md")
    _write(structure.concepts_dir / "projects" / "alpha.md", _page("raw/edited.md"))
    _write(structure.concepts_dir / "projects" / "beta.md", _page("raw/settled.md"))
    _write(structure.concepts_dir / "archive" / "old.md", _page("raw/settled.md"))
    _write(structure.concepts_dir / "overview.md", _page())
    (structure.concepts_dir / "drafts").mkdir()

    tree = _get_tree(vault.client, _TREE)

    statuses = _statuses(tree)
    assert statuses["projects/alpha"] == "tracked-modified"
    assert statuses["projects/beta"] == "tracked-clean"
    assert statuses["projects"] == "tracked-modified"
    assert statuses["archive/old"] == "tracked-clean"
    assert statuses["archive"] == "tracked-clean"
    assert statuses["drafts"] is None
    assert statuses["overview"] == "tracked-clean"
    folder_flags = [bool(node["is_dir"]) for node in tree]
    assert folder_flags == sorted(folder_flags, reverse=True), "folders list before pages"
    assert tree[-1]["id"] == "overview"


def test_pages_carry_no_ingest_status_before_the_first_compile(vault: _Vault) -> None:
    _write(vault.structure.concepts_dir / "notes" / "idea.md", _page("raw/never-compiled.md"))

    statuses = _statuses(_get_tree(vault.client, _TREE))

    assert statuses["notes"] is None
    assert statuses["notes/idea"] is None


def test_a_page_that_cannot_be_read_has_no_ingest_status(vault: _Vault, monkeypatch: pytest.MonkeyPatch) -> None:
    structure = vault.structure
    _write(structure.raw_dir / "edited.md", "before")
    _edit_after_compile(structure, "edited.md")
    _write(structure.concepts_dir / "readable.md", _page("raw/edited.md"))
    _write(structure.concepts_dir / "locked.md", _page("raw/edited.md"))
    real_read_text = Path.read_text

    def read_text(self: Path, encoding: str | None = None, errors: str | None = None) -> str:
        if self.name == "locked.md":
            raise PermissionError(f"cannot read {self.name}")
        return real_read_text(self, encoding=encoding, errors=errors)

    monkeypatch.setattr(Path, "read_text", read_text)

    statuses = _statuses(_get_tree(vault.client, _TREE))

    assert statuses["readable"] == "tracked-modified"
    assert statuses["locked"] is None


def test_the_concept_tree_is_empty_without_a_concepts_directory(vault: _Vault) -> None:
    shutil.rmtree(vault.structure.concepts_dir)

    assert _get_tree(vault.client, _TREE) == []


def test_a_raw_folder_carries_the_worst_ingest_status_of_its_files(vault: _Vault) -> None:
    raw_dir = vault.structure.raw_dir
    _write(raw_dir / "papers" / "settled.md", "settled")
    _write(raw_dir / "papers" / "edited.md", "before")
    _write(raw_dir / "papers" / "figure.txt", "not markdown")
    _write(raw_dir / "web" / "clip.md", "clip")
    (raw_dir / "scratch").mkdir()
    _edit_after_compile(vault.structure, "papers/edited.md")
    _write(raw_dir / "added.md", "written after the compile")

    statuses = _statuses(_get_tree(vault.client, _RAW_TREE))

    assert statuses["papers/edited"] == "tracked-modified"
    assert statuses["papers/settled"] == "tracked-clean"
    assert statuses["papers"] == "tracked-modified"
    assert statuses["web/clip"] == "tracked-clean"
    assert statuses["web"] == "tracked-clean"
    assert statuses["scratch"] is None
    assert statuses["added"] == "tracked-modified"
    assert "papers/figure" not in statuses, "only markdown files are listed"


def test_raw_files_carry_no_ingest_status_before_the_first_compile(vault: _Vault) -> None:
    _write(vault.structure.raw_dir / "papers" / "intro.md", "intro")

    statuses = _statuses(_get_tree(vault.client, _RAW_TREE))

    assert statuses["papers"] is None
    assert statuses["papers/intro"] is None


def test_the_raw_tree_is_empty_without_a_raw_directory(vault: _Vault) -> None:
    shutil.rmtree(vault.structure.raw_dir)

    assert _get_tree(vault.client, _RAW_TREE) == []
