"""The recommended shelf over HTTP: what the Discover tab receives while its search box is empty.

[INPUT]
- app.api.skills.discovery::router (POS: the /recommended, /detail and /search routes under test)
- app.core.skills.marketplace.market_service::market_service (POS: the orchestrator the routes call)
- assets/recommended_skills.yaml: the shipped manifest the routes serve

[OUTPUT]
- pytest suite: the shelf lists every manifest entry as a pinned third-party git skill with its license, in the
  caller's language; it reports which entries are installed; a recommendation resolves for preview and install by
  name; an open search never returns one

[POS]
Contract between the recommended-skills manifest and the Discover tab, with the real manifest and no network.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.skills.discovery import router as discovery_router
from app.core.skills.marketplace.market_service import market_service
from app.core.skills.marketplace.recommended import MANIFEST_PATH, RECOMMENDED_SOURCE, load_recommended_skills


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(market_service, "_get_installed_versions", AsyncMock(return_value={}))
    monkeypatch.setattr(market_service, "get_installed_local_ids_by_name", AsyncMock(return_value={}))
    monkeypatch.setattr(market_service, "ensure_clawhub_registry", AsyncMock())
    app = FastAPI(title="Discovery Recommended")
    app.include_router(discovery_router, prefix="/api/v1/skills")
    return TestClient(app, raise_server_exceptions=False)


def test_the_shelf_lists_every_manifest_entry_as_a_pinned_third_party_git_skill(client: TestClient) -> None:
    manifest = load_recommended_skills(MANIFEST_PATH)

    response = client.get("/api/v1/skills/discovery/recommended")

    assert response.status_code == 200
    body = response.json()
    assert (body["total"], body["query"]) == (len(manifest), "")
    assert [item["name"] for item in body["results"]] == [skill.name for skill in manifest]
    for item, skill in zip(body["results"], manifest, strict=True):
        assert item["source"] == RECOMMENDED_SOURCE
        assert (item["install_method"], item["install_url"]) == ("git", skill.repository)
        assert (item["subdirectory"], item["license"], item["author"]) == (skill.path, skill.license, skill.author)
        assert item["installed_version"] == ""


@pytest.mark.parametrize(
    ("accept_language", "language"),
    [("zh-CN,zh;q=0.9,en;q=0.8", "zh"), ("en-US,en;q=0.9", "en")],
)
def test_the_summary_follows_the_callers_language(client: TestClient, accept_language: str, language: str) -> None:
    manifest = load_recommended_skills(MANIFEST_PATH)

    response = client.get("/api/v1/skills/discovery/recommended", headers={"Accept-Language": accept_language})

    descriptions = [item["description"] for item in response.json()["results"]]
    assert descriptions == [skill.summary[language] for skill in manifest]


def test_an_installed_recommendation_reports_its_local_install(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    name = load_recommended_skills(MANIFEST_PATH)[0].name
    monkeypatch.setattr(market_service, "_get_installed_versions", AsyncMock(return_value={name: "1.0.0"}))
    monkeypatch.setattr(market_service, "get_installed_local_ids_by_name", AsyncMock(return_value={name: f"local::{name}"}))

    item = client.get("/api/v1/skills/discovery/recommended").json()["results"][0]

    assert (item["installed_version"], item["installed_skill_id"]) == ("1.0.0", f"local::{name}")


def test_a_recommendation_resolves_by_name_for_preview_and_install(client: TestClient) -> None:
    skill = load_recommended_skills(MANIFEST_PATH)[0]

    response = client.get(f"/api/v1/skills/discovery/detail/{RECOMMENDED_SOURCE}/{skill.name}")

    assert response.status_code == 200
    detail = response.json()
    assert (detail["id"], detail["source"], detail["license"]) == (skill.name, RECOMMENDED_SOURCE, skill.license)
    assert detail["subdirectory"] == skill.path


def test_an_unknown_recommendation_is_not_found(client: TestClient) -> None:
    response = client.get(f"/api/v1/skills/discovery/detail/{RECOMMENDED_SOURCE}/not-on-the-shelf")

    assert response.status_code == 404


def test_an_open_search_never_returns_a_recommendation(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    for source in market_service._base._sources:
        if source.source_name != RECOMMENDED_SOURCE:
            monkeypatch.setattr(source, "search", AsyncMock(return_value=[]))
    market_service._base._search_cache.clear()
    name = load_recommended_skills(MANIFEST_PATH)[0].name

    response = client.get("/api/v1/skills/discovery/search", params={"q": name})

    assert response.status_code == 200
    assert response.json()["results"] == []
