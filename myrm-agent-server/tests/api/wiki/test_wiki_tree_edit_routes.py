"""POST /api/v1/wiki/tree/folder, PUT /api/v1/wiki/tree/move and DELETE /api/v1/wiki/tree/folder: the page index follows
every move and delete, and a request that cannot be done is refused or fails without touching the vault."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure

from tests.support.wiki_clip_client import build_wiki_client, bypass_loopback_auth, cleanup_wiki_client

_FOLDER = "/api/v1/wiki/tree/folder"
_MOVE = "/api/v1/wiki/tree/move"
_NOTE = "zebrafish genome notes " * 4


@dataclass(frozen=True, slots=True)
class _Vault:
    client: TestClient
    structure: WikiStructure

    def create_note(self, name: str) -> None:
        response = self.client.post("/api/v1/wiki/apply", json={"op": "create_note", "concept_name": name, "body": _NOTE})
        assert response.status_code == 200, response.text

    def search(self) -> list[str]:
        """The pages the index finds for the notes' text, sorted."""
        response = self.client.get("/api/v1/wiki/concepts", params={"query": "zebrafish"})
        assert response.status_code == 200, response.text
        return sorted(response.json()["concepts"])

    def move(self, source: str, target: str) -> int:
        return self.client.put(_MOVE, json={"source_path": source, "target_path": target}).status_code


@pytest.fixture
def vault(tmp_path: Path) -> Iterator[_Vault]:
    with bypass_loopback_auth():
        client, _archiver, structure = build_wiki_client(tmp_path)
        try:
            yield _Vault(client, structure)
        finally:
            cleanup_wiki_client(client)


def test_creating_a_folder_files_it_under_a_sanitized_path(vault: _Vault) -> None:
    response = vault.client.post(_FOLDER, json={"path": "Research Notes/Q1 (Draft)"})

    assert response.status_code == 200, response.text
    assert response.json() == {"success": True, "message": "Folder research-notes/q1-draft created"}
    assert (vault.structure.concepts_dir / "research-notes" / "q1-draft").is_dir()


def test_creating_a_folder_twice_is_not_an_error(vault: _Vault) -> None:
    first = vault.client.post(_FOLDER, json={"path": "lab"})
    again = vault.client.post(_FOLDER, json={"path": "lab"})

    assert (first.status_code, again.status_code) == (200, 200)
    assert again.json()["success"] is True


def test_creating_a_folder_under_a_file_fails_with_a_server_error(vault: _Vault) -> None:
    (vault.structure.concepts_dir / "occupied").write_text("a file, not a folder", encoding="utf-8")

    response = vault.client.post(_FOLDER, json={"path": "occupied/inner"})

    assert response.status_code == 500
    assert response.json()["detail"] == "Folder creation failed"


def test_a_moved_page_is_searchable_under_its_new_name_only(vault: _Vault) -> None:
    vault.create_note("lab/alpha-note")
    assert vault.search() == ["lab/alpha-note"]

    assert vault.move("lab/alpha-note", "archive/alpha-note") == 200

    assert vault.search() == ["archive/alpha-note"]
    assert (vault.structure.concepts_dir / "archive" / "alpha-note.md").is_file()
    assert not (vault.structure.concepts_dir / "lab" / "alpha-note.md").exists()


def test_a_moved_folder_is_searchable_under_its_new_names_only(vault: _Vault) -> None:
    vault.create_note("lab/alpha-note")
    vault.create_note("lab/beta-note")

    assert vault.move("lab", "vault/lab") == 200

    assert vault.search() == ["vault/lab/alpha-note", "vault/lab/beta-note"]


def test_moving_a_missing_source_is_not_found_and_creates_nothing(vault: _Vault) -> None:
    response = vault.client.put(_MOVE, json={"source_path": "ghost", "target_path": "elsewhere"})

    assert response.status_code == 404
    assert not list(vault.structure.concepts_dir.glob("elsewhere*"))


def test_moving_onto_an_existing_page_is_refused_and_changes_nothing(vault: _Vault) -> None:
    vault.create_note("lab/alpha-note")
    vault.create_note("lab/beta-note")

    response = vault.client.put(_MOVE, json={"source_path": "lab/alpha-note", "target_path": "lab/beta-note"})

    assert response.status_code == 400
    assert response.json()["detail"] == "Target already exists"
    assert vault.search() == ["lab/alpha-note", "lab/beta-note"]


def test_a_move_that_fails_leaves_the_page_where_it_was(vault: _Vault) -> None:
    vault.create_note("lab/alpha-note")
    (vault.structure.concepts_dir / "blocker").write_text("a file, not a folder", encoding="utf-8")

    response = vault.client.put(_MOVE, json={"source_path": "lab/alpha-note", "target_path": "blocker/alpha-note"})

    assert response.status_code == 500
    assert response.json()["detail"] == "Move operation failed"
    assert (vault.structure.concepts_dir / "lab" / "alpha-note.md").is_file()
    assert vault.search() == ["lab/alpha-note"]


def test_a_deleted_folder_leaves_neither_files_nor_index_entries(vault: _Vault) -> None:
    vault.create_note("lab/alpha-note")
    vault.create_note("keep/beta-note")

    response = vault.client.delete(_FOLDER, params={"path": "lab"})

    assert response.status_code == 200, response.text
    assert response.json() == {"success": True, "message": "Folder deleted. Unindexed 1 files."}
    assert not (vault.structure.concepts_dir / "lab").exists()
    assert vault.search() == ["keep/beta-note"]


def test_deleting_a_missing_folder_is_reported_as_a_server_error(vault: _Vault) -> None:
    response = vault.client.delete(_FOLDER, params={"path": "ghost"})

    assert response.status_code == 500
    assert response.json()["detail"] == "Folder deletion failed"
