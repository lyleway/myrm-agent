"""The endpoints that read a workspace's file system do it off the event loop.

[INPUT]
- app.api.files (POS: the browse, search and @-reference suggestion endpoints of the workspace)
- tests.support.minimal_app::build_minimal_app (POS: the files router mounted on a bare app)

[OUTPUT]
Fails when listing a folder, walking the tree, searching file names, previewing a file or building the @ suggestions
(workspace files and wiki concepts) blocks the event loop; the blockbuster gate that wraps every test in this directory
reports blocking calls made under ``app.*`` frames.

[POS]
tests/blocking_io/test_files_workspace_scan.py; an agent that writes files makes the Files page refresh for each of
them, and a refresh that holds the loop stalls every other request of the process.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.files import suggest
from app.services.chat.chat_service import ChatService
from tests.support.minimal_app import build_minimal_app

app = build_minimal_app(preset="files")


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


@pytest.fixture
def workspace(tmp_path: Path) -> str:
    (tmp_path / "src" / "components").mkdir(parents=True)
    (tmp_path / "src" / "app.ts").write_text("export default {};")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "guide.md").write_text("# Guide")
    (tmp_path / "readme.md").write_text("# Hello")
    (tmp_path / "id_rsa").write_text("-----BEGIN-----")
    (tmp_path / ".hidden").write_text("h")
    return str(tmp_path)


@pytest.fixture
def chat(monkeypatch: pytest.MonkeyPatch, workspace: str) -> str:
    """A chat whose workspace is the temporary folder."""

    async def get_chat_metadata(chat_id: str, *, include_trashed: bool = False) -> SimpleNamespace:
        return SimpleNamespace(id=chat_id, workspace_dir=workspace, project_id=None, agent_id=None)

    async def ensure_default_workspace_dir(chat_id: str) -> str:
        return workspace

    monkeypatch.setattr(ChatService, "get_chat_metadata", get_chat_metadata)
    monkeypatch.setattr(ChatService, "ensure_default_workspace_dir", ensure_default_workspace_dir)
    return "chat_1"


async def test_listing_the_folders_of_a_directory_never_blocks_the_event_loop(client: AsyncClient, workspace: str) -> None:
    response = await client.get("/api/v1/files/browse", params={"path": workspace})

    assert response.status_code == 200
    assert [entry["name"] for entry in response.json()["data"]["entries"]] == ["docs", "src"]


async def test_walking_the_file_tree_never_blocks_the_event_loop(client: AsyncClient, workspace: str) -> None:
    response = await client.get("/api/v1/files/browse/files", params={"path": workspace, "depth": 2})

    assert response.status_code == 200
    names = [entry["name"] for entry in response.json()["data"]["entries"]]
    assert names == ["docs", "src", "readme.md"]


async def test_searching_file_names_never_blocks_the_event_loop(client: AsyncClient, workspace: str) -> None:
    response = await client.get("/api/v1/files/browse/search", params={"q": "app", "workspace": workspace})

    assert response.status_code == 200
    assert [item["relative_path"] for item in response.json()["data"]["results"]] == ["src/app.ts"]


async def test_previewing_a_text_file_never_blocks_the_event_loop(client: AsyncClient, chat: str) -> None:
    response = await client.get("/api/v1/files/browse/content", params={"chat_id": chat, "path": "readme.md"})

    assert response.status_code == 200
    assert response.text == "# Hello"
    assert response.headers["content-disposition"].startswith("inline")


async def test_previewing_a_binary_file_never_blocks_the_event_loop(client: AsyncClient, workspace: str) -> None:
    picture = b"\x89PNG\r\n\x1a\n" + bytes(range(64))
    (Path(workspace) / "logo.png").write_bytes(picture)

    response = await client.get("/api/v1/files/browse/content", params={"path": "logo.png", "workspace": workspace})

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content == picture


async def test_suggesting_workspace_files_never_blocks_the_event_loop(client: AsyncClient, chat: str) -> None:
    response = await client.get("/api/v1/files/suggest", params={"chat_id": chat, "q": "app", "source": "workspace"})

    assert response.status_code == 200
    assert [item["relative_path"] for item in response.json()["data"]["results"]] == ["src/app.ts"]


async def test_suggesting_wiki_concepts_never_blocks_the_event_loop(
    client: AsyncClient, chat: str, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    vault = tmp_path_factory.mktemp("vault")
    concepts = vault / "wiki" / "concepts"
    concepts.mkdir(parents=True)
    (concepts / "gateway.md").write_text("# Gateway design\n")

    async def no_stored_files(**_: object) -> list[object]:
        return []

    monkeypatch.setattr(suggest, "files_service", SimpleNamespace(list_files=no_stored_files))
    monkeypatch.setattr("app.services.wiki.vault.resolve_wiki_vault_path", lambda agent_id=None: vault)

    response = await client.get("/api/v1/files/suggest", params={"chat_id": chat, "q": "gate", "source": "all"})

    assert response.status_code == 200
    wiki = [item for item in response.json()["data"]["results"] if item["source"] == "wiki"]
    assert [item["concept_name"] for item in wiki] == ["gateway"]
    assert wiki[0]["description"] == "Gateway design"
