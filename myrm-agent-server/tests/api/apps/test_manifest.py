"""The per-app manifest route and its shared vectors with the frontend implementation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.apps.manifest import build_app_manifest, router

_VECTORS = Path(__file__).resolve().parents[4] / "shared" / "config" / "app_manifest_vectors.json"


def _app() -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.include_router(router)
    return app


def test_build_app_manifest_matches_shared_vectors() -> None:
    cases = json.loads(_VECTORS.read_text(encoding="utf-8"))["cases"]
    for case in cases:
        assert build_app_manifest(case["artifactId"], case["rawName"]) == case["expected"], case["artifactId"]


def test_manifest_route_sets_manifest_content_type_and_cache_headers() -> None:
    client = TestClient(_app())

    response = client.get("/apps/art-1/manifest.webmanifest", params={"name": " Rain & Sun "})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/manifest+json")
    assert response.headers["cache-control"] == "public, max-age=3600"
    assert response.headers["x-content-type-options"] == "nosniff"
    body = response.json()
    assert (body["id"], body["name"], body["short_name"], body["start_url"]) == (
        "/apps/art-1/",
        "Rain & Sun",
        "Rain & Sun",
        "/apps/art-1/?mode=focused",
    )


@pytest.mark.parametrize("artifact_id", ["bad.id", "a" * 65])
def test_invalid_app_ids_return_404_without_a_body(artifact_id: str) -> None:
    response = TestClient(_app()).get(f"/apps/{artifact_id}/manifest.webmanifest")

    assert response.status_code == 404
    assert response.content == b""


def test_missing_name_falls_back_to_the_product_name() -> None:
    response = TestClient(_app()).get("/apps/art-2/manifest.webmanifest")

    assert response.status_code == 200
    assert response.json()["name"] == "MyrmAgent"
