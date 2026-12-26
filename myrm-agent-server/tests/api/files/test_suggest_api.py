from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from myrm_agent_harness.toolkits.storage.local import LocalStorageBackend
from myrm_agent_harness.toolkits.wiki import WikiStructure

from app.api.files import suggest
from app.core.storage import FilesService
from app.services.chat import effective_workspace
from app.services.chat.chat_service import ChatService
from app.services.wiki import vault
from tests.support.minimal_app import build_minimal_app

SPECIAL_LABELS = ["@staged", "@diff", "@folder:", "@url:", "@wiki:"]

app = build_minimal_app(preset="files")


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def client():
    transport = ASGITransport(app=app)  # type: ignore[arg-type]
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.fixture
def workspace(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "appChrome.tsx").write_text("export default null")
    (tmp_path / "src" / "components").mkdir()
    return str(tmp_path)


@pytest.fixture(autouse=True)
def chat_workspace(monkeypatch, workspace: str):
    async def get_chat_metadata(chat_id: str, *, include_trashed: bool = False):
        return SimpleNamespace(
            id=chat_id,
            workspace_dir=workspace,
            project_id=None,
            agent_id=None,
        )

    async def ensure_default_workspace_dir(chat_id: str):
        return workspace

    monkeypatch.setattr(ChatService, "get_chat_metadata", get_chat_metadata)
    monkeypatch.setattr(ChatService, "ensure_default_workspace_dir", ensure_default_workspace_dir)


@pytest.mark.anyio
async def test_suggest_workspace_file_by_camel_boundary(client: AsyncClient):
    resp = await client.get("/api/v1/files/suggest", params={"chat_id": "chat_1", "q": "Chrome"})

    assert resp.status_code == 200
    results = resp.json()["data"]["results"]
    match = next(item for item in results if item["basename"] == "appChrome.tsx")
    assert match["source"] == "workspace"
    assert match["reference_type"] == "workspace_file"
    assert match["relative_path"] == "src/appChrome.tsx"
    assert "path" not in match


@pytest.mark.anyio
async def test_suggest_directory_path_mode(client: AsyncClient):
    resp = await client.get(
        "/api/v1/files/suggest",
        params={"chat_id": "chat_1", "q": "src/", "kind": "directory"},
    )

    assert resp.status_code == 200
    results = resp.json()["data"]["results"]
    assert [item["relative_path"] for item in results] == ["src/components"]


@pytest.mark.anyio
async def test_suggest_uploaded_files_hides_an_incognito_upload_from_other_chats(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, tmp_path
):
    service = FilesService(LocalStorageBackend(tmp_path / "storage"))
    monkeypatch.setattr(suggest, "files_service", service)
    await service.upload_file("tax-return.pdf", b"x", source_chat_id="chat_incognito")
    await service.upload_file("tax-notes.txt", b"y")

    async def labels(chat_id: str) -> list[str]:
        resp = await client.get("/api/v1/files/suggest", params={"chat_id": chat_id, "q": "tax", "source": "uploaded"})
        assert resp.status_code == 200
        return sorted(item["basename"] for item in resp.json()["data"]["results"])

    assert await labels("chat_incognito") == ["tax-notes.txt", "tax-return.pdf"]
    assert await labels("chat_other") == ["tax-notes.txt"]


@pytest.mark.anyio
async def test_suggest_generated_files_lists_only_the_generated_ones_that_match(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    service = FilesService(LocalStorageBackend(tmp_path / "storage"))
    monkeypatch.setattr(suggest, "files_service", service)
    await service.save_generated_file("report.pdf", b"x")
    await service.save_generated_file("budget.csv", b"x")
    await service.upload_file("report-notes.txt", b"y")

    resp = await client.get("/api/v1/files/suggest", params={"chat_id": "chat_1", "q": "report", "source": "generated"})

    assert resp.status_code == 200
    results = resp.json()["data"]["results"]
    assert [(item["basename"], item["source"], item["reference_type"]) for item in results] == [
        ("report.pdf", "generated", "generated_file")
    ]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("query", "labels"),
    [("", SPECIAL_LABELS), ("@", SPECIAL_LABELS), ("@st", ["@staged"]), ("wi", ["@wiki:"]), ("zzz", [])],
)
async def test_special_references_match_a_query_with_or_without_the_at_sign(
    client: AsyncClient, query: str, labels: list[str]
) -> None:
    resp = await client.get("/api/v1/files/suggest", params={"chat_id": "chat_1", "q": query, "source": "special"})

    assert resp.status_code == 200
    assert [item["label"] for item in resp.json()["data"]["results"]] == labels


async def _no_chat(chat_id: str, *, include_trashed: bool = False) -> None:
    return None


@pytest.mark.anyio
async def test_suggest_refuses_an_unknown_chat(client: AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ChatService, "get_chat_metadata", _no_chat)

    resp = await client.get("/api/v1/files/suggest", params={"chat_id": "missing", "q": "x"})

    assert resp.status_code == 400
    assert "Unknown chat_id" in resp.text


@pytest.mark.anyio
async def test_the_workspace_of_an_unknown_chat_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ChatService, "get_chat_metadata", _no_chat)

    with pytest.raises(HTTPException) as refused:
        await suggest._resolve_workspace("missing")

    assert refused.value.status_code == 400


@pytest.mark.anyio
async def test_a_chat_without_a_workspace_gets_no_workspace_suggestions(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_workspace(chat: object, *, jit_fallback: bool = True, persist_jit: bool = False) -> None:
        return None

    monkeypatch.setattr(effective_workspace, "resolve_effective_chat_workspace", no_workspace)

    resp = await client.get("/api/v1/files/suggest", params={"chat_id": "chat_1", "q": "Chrome", "source": "workspace"})

    assert resp.status_code == 200
    assert resp.json()["data"]["results"] == []


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["deleted", "file"])
async def test_a_workspace_that_is_gone_or_is_a_file_gets_no_workspace_suggestions(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, kind: str
) -> None:
    stale = tmp_path / "stale-workspace"
    if kind == "file":
        stale.write_text("not a directory")

    async def stale_workspace(chat: object, *, jit_fallback: bool = True, persist_jit: bool = False) -> str:
        return str(stale)

    monkeypatch.setattr(effective_workspace, "resolve_effective_chat_workspace", stale_workspace)

    resp = await client.get("/api/v1/files/suggest", params={"chat_id": "chat_1", "q": "Chrome", "source": "workspace"})

    assert resp.status_code == 200
    assert resp.json()["data"]["results"] == []


@pytest.fixture
def concepts(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> WikiStructure:
    """A wiki vault with two concepts, one of them inside a folder."""
    structure = WikiStructure(tmp_path / "vault")
    (structure.concepts_dir / "ai").mkdir(parents=True)
    (structure.concepts_dir / "ai" / "Transformers.md").write_text("# Transformers explained\n")
    (structure.concepts_dir / "Embedding.md").write_text("# Vectors\n")
    monkeypatch.setattr(vault, "resolve_wiki_vault_path", lambda agent_id: tmp_path / "vault")
    return structure


def test_wiki_concepts_match_by_name_and_by_folder_path(concepts: WikiStructure) -> None:
    by_name = suggest._suggest_wiki("trans")
    by_path = suggest._suggest_wiki("ai/trans")

    assert [item.concept_name for item in by_name] == ["ai/Transformers"]
    assert by_name[0].description == "Transformers explained"
    assert [item.concept_name for item in by_path] == ["ai/Transformers"]
    assert suggest._suggest_wiki("zzz") == []
    assert sorted(item.concept_name or "" for item in suggest._suggest_wiki("")) == ["Embedding", "ai/Transformers"]


def test_a_concept_outside_the_concepts_folder_is_named_by_its_file_stem(
    concepts: WikiStructure, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    stray = tmp_path / "stray" / "Loose.md"
    stray.parent.mkdir()
    stray.write_text("# Loose notes\n")
    ghost = concepts.concepts_dir / "Ghost.md"
    monkeypatch.setattr(WikiStructure, "list_concepts", lambda self: [stray, ghost])

    by_name = {item.concept_name: item for item in suggest._suggest_wiki("")}

    assert set(by_name) == {"Loose", "Ghost"}
    assert by_name["Loose"].description == "Loose notes"
    assert by_name["Ghost"].description is None


def test_wiki_suggestions_are_empty_when_the_vault_cannot_be_opened(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def unavailable(agent_id: str | None) -> Path:
        raise RuntimeError("vault unavailable")

    monkeypatch.setattr(vault, "resolve_wiki_vault_path", unavailable)

    with caplog.at_level(logging.DEBUG, logger=suggest.logger.name):
        assert suggest._suggest_wiki("x") == []

    assert "Wiki suggest unavailable: vault unavailable" in caplog.text
