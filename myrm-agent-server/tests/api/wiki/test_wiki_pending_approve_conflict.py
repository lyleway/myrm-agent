"""Approving a pending wiki draft refuses a page edited after the draft was written.

The mapping test pins each way an approval can be refused to its own status and code. The conflict tests run
a real pending manager over a temporary vault, so the refusal comes from the shipped comparison and not from
a stub.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from myrm_agent_harness.toolkits.wiki.core.frontmatter_contract import FrontmatterValidationError
from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure
from myrm_agent_harness.toolkits.wiki.pipeline.pending import WikiPendingEditsManager
from myrm_agent_harness.toolkits.wiki.pipeline.publication import (
    PageChangedSinceDraftError,
    StalePendingApprovalError,
    publish_concept_article,
    read_page_fingerprint,
)
from myrm_agent_harness.toolkits.wiki.retrieval.indexer import WikiIndexer

from app.api.wiki.router import _get_wiki_archiver
from tests.api.wiki.test_wiki_api import _FakeIdentity
from tests.support.minimal_app import build_minimal_app

_APPROVE = "/api/v1/wiki/pending/{edit_id}/approve"
_TOPIC = "Topic"

PendingServer = Callable[[WikiPendingEditsManager | MagicMock], TestClient]


def _page(text: str) -> str:
    return f"---\ntype: concept\n---\n\n## Compiled Truth\n{text}\n"


async def _stage_draft_over_current_page(manager: WikiPendingEditsManager, structure: WikiStructure) -> int:
    fingerprint = read_page_fingerprint(structure, _TOPIC)
    return await manager.stage_pending_edit(_TOPIC, _page("draft"), base_fingerprint=fingerprint)


@pytest.fixture(autouse=True)
def _bypass_auth() -> Iterator[None]:
    with patch("app.middleware.auth.resolve_identity", return_value=_FakeIdentity()):
        yield


@pytest.fixture
def vault_mutated() -> Iterator[AsyncMock]:
    """The cache refresh that follows a merged approval; it needs a live archiver, so it is replaced."""
    with (
        patch("app.api.wiki.routes.vault_effects._after_wiki_vault_mutation", new_callable=AsyncMock) as mutated,
        patch("app.api.wiki.routes.vault_effects._refresh_wiki_cognitive_map"),
    ):
        yield mutated


@pytest.fixture
def serve_pending() -> Iterator[PendingServer]:
    app = build_minimal_app(preset="wiki")

    def serve(pending_mgr: WikiPendingEditsManager | MagicMock) -> TestClient:
        archiver = MagicMock()
        archiver._pending_mgr = pending_mgr

        async def override_archiver() -> MagicMock:
            return archiver

        app.dependency_overrides[_get_wiki_archiver] = override_archiver
        return TestClient(app)

    yield serve
    app.dependency_overrides.clear()


@pytest.fixture
def structure(tmp_path: Path) -> WikiStructure:
    wiki = WikiStructure(tmp_path)
    wiki.ensure_structure()
    return wiki


@pytest.fixture
def indexer() -> AsyncMock:
    mock = AsyncMock(spec=WikiIndexer)
    mock.upsert = AsyncMock()
    mock.extract_and_upsert_edges = MagicMock()
    return mock


@pytest.fixture
def manager(structure: WikiStructure, indexer: AsyncMock) -> WikiPendingEditsManager:
    return WikiPendingEditsManager(structure, indexer=indexer)


@pytest.mark.parametrize(
    ("refusal", "status", "code"),
    [
        (PageChangedSinceDraftError("page changed"), 409, "stale_base"),
        (StalePendingApprovalError("sources changed"), 422, "stale_pending"),
        (FrontmatterValidationError(("missing type",)), 422, "invalid_frontmatter"),
    ],
)
def test_each_refused_approval_maps_to_its_own_status_and_code(
    serve_pending: PendingServer, vault_mutated: AsyncMock, refusal: ValueError, status: int, code: str
) -> None:
    pending_mgr = MagicMock()
    pending_mgr.approve_edit = AsyncMock(side_effect=refusal)

    response = serve_pending(pending_mgr).post(_APPROVE.format(edit_id=1), json={})

    assert response.status_code == status, response.text
    assert response.json()["detail"]["code"] == code
    vault_mutated.assert_not_awaited()


@pytest.mark.asyncio
async def test_approve_route_answers_409_and_keeps_the_newer_page(
    serve_pending: PendingServer,
    vault_mutated: AsyncMock,
    structure: WikiStructure,
    indexer: AsyncMock,
    manager: WikiPendingEditsManager,
) -> None:
    await publish_concept_article(structure, indexer, _TOPIC, _page("version zero"))
    edit_id = await _stage_draft_over_current_page(manager, structure)
    await publish_concept_article(structure, indexer, _TOPIC, _page("newer human edit"))
    page_path = structure.get_concept_file_path(_TOPIC)
    edited = page_path.read_text(encoding="utf-8")

    response = serve_pending(manager).post(_APPROVE.format(edit_id=edit_id), json={})

    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "stale_base"
    assert "Regenerate" in detail["message"]
    assert page_path.read_text(encoding="utf-8") == edited
    assert [edit["id"] for edit in manager.get_pending_edits()] == [edit_id]
    vault_mutated.assert_not_awaited()


@pytest.mark.asyncio
async def test_approve_route_merges_a_draft_over_the_unchanged_page(
    serve_pending: PendingServer,
    vault_mutated: AsyncMock,
    structure: WikiStructure,
    indexer: AsyncMock,
    manager: WikiPendingEditsManager,
) -> None:
    await publish_concept_article(structure, indexer, _TOPIC, _page("version zero"))
    edit_id = await _stage_draft_over_current_page(manager, structure)

    response = serve_pending(manager).post(_APPROVE.format(edit_id=edit_id), json={})

    assert response.status_code == 200, response.text
    assert "draft" in structure.get_concept_file_path(_TOPIC).read_text(encoding="utf-8")
    assert manager.get_pending_edits() == []
    vault_mutated.assert_awaited_once()
