"""GET /api/v1/wiki/concepts: the plain listing pages by offset, a search returns at most ``limit`` matches and does not page."""

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from app.api.wiki.archiver_dependency import get_scoped_wiki_archiver
from tests.support.minimal_app import build_minimal_app
from tests.support.wiki_clip_client import bypass_loopback_auth

_NAMES = ("alpha", "beta", "gamma")


@pytest.fixture
def indexer() -> MagicMock:
    """The page index behind the archiver: a search finds the three pages, best first."""
    fake = MagicMock()
    fake.search = AsyncMock(return_value=[(name, 1.0 - rank / 10) for rank, name in enumerate(_NAMES)])
    return fake


@pytest.fixture
def archiver(indexer: MagicMock, tmp_path: Path) -> MagicMock:
    """A vault holding the three pages, backed by ``indexer``."""
    concepts_dir = tmp_path / "wiki" / "concepts"
    fake = MagicMock()
    fake._query_engine._indexer = indexer
    fake._structure.concepts_dir = concepts_dir
    fake._structure.list_concepts.return_value = [concepts_dir / f"{name}.md" for name in _NAMES]
    return fake


@pytest.fixture
def client(archiver: MagicMock) -> Iterator[TestClient]:
    app = build_minimal_app(preset="wiki")
    app.dependency_overrides[get_scoped_wiki_archiver] = lambda: archiver
    with bypass_loopback_auth():
        yield TestClient(app)


def test_a_search_returns_the_matches_best_first_and_whether_more_exist(client: TestClient, indexer: MagicMock) -> None:
    response = client.get("/api/v1/wiki/concepts", params={"query": "kelvin", "limit": 2})

    assert response.status_code == 200, response.text
    assert response.json() == {"concepts": ["alpha", "beta"], "total": 2, "has_more": True}
    indexer.search.assert_awaited_once_with("kelvin", limit=3)


@pytest.mark.parametrize("offset_params", [{}, {"offset": 0}], ids=["no-offset", "offset-zero"])
def test_a_search_without_an_offset_is_answered(client: TestClient, indexer: MagicMock, offset_params: dict[str, int]) -> None:
    response = client.get("/api/v1/wiki/concepts", params={"query": "kelvin", **offset_params})

    assert response.status_code == 200, response.text
    assert response.json() == {"concepts": list(_NAMES), "total": 3, "has_more": False}
    indexer.search.assert_awaited_once_with("kelvin", limit=101)


def test_a_search_refuses_an_offset_above_zero_instead_of_ignoring_it(client: TestClient, indexer: MagicMock) -> None:
    response = client.get("/api/v1/wiki/concepts", params={"query": "kelvin", "offset": 1})

    assert response.status_code == 400
    assert response.json()["detail"] == "A concept search does not page: omit offset or send 0"
    indexer.search.assert_not_awaited()


@pytest.mark.parametrize("params", [{"offset": -1}, {"query": "kelvin", "offset": -1}], ids=["listing", "search"])
def test_a_negative_offset_is_refused_in_both_states(
    client: TestClient, indexer: MagicMock, params: dict[str, str | int]
) -> None:
    response = client.get("/api/v1/wiki/concepts", params=params)

    assert response.status_code == 422
    indexer.search.assert_not_awaited()


def test_the_plain_listing_pages_by_offset(client: TestClient, indexer: MagicMock) -> None:
    response = client.get("/api/v1/wiki/concepts", params={"limit": 1, "offset": 1})

    assert response.status_code == 200, response.text
    assert response.json() == {"concepts": ["beta"], "total": 3, "has_more": True}
    indexer.search.assert_not_awaited()


def test_the_plain_listing_names_a_vault_page_by_its_path_and_a_public_mount_page_by_its_file_name(
    client: TestClient, archiver: MagicMock, tmp_path: Path
) -> None:
    concepts_dir = archiver._structure.concepts_dir
    archiver._structure.list_concepts.return_value = [concepts_dir / "lab" / "beta.md", tmp_path / "public" / "handbook.md"]

    response = client.get("/api/v1/wiki/concepts")

    assert response.status_code == 200, response.text
    assert response.json() == {"concepts": ["lab/beta", "handbook"], "total": 2, "has_more": False}


def test_an_empty_query_is_the_plain_listing_and_pages(client: TestClient, indexer: MagicMock) -> None:
    response = client.get("/api/v1/wiki/concepts", params={"query": "", "limit": 1, "offset": 2})

    assert response.status_code == 200, response.text
    assert response.json() == {"concepts": ["gamma"], "total": 3, "has_more": False}
    indexer.search.assert_not_awaited()
