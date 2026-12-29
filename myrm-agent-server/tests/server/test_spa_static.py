"""The Vite SPA static handler: cache headers, client-route fallback and backend-namespace isolation."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.server.spa_static import SpaStaticApp, register_spa_static


def _dist(tmp_path: Path) -> Path:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>spa</title>", encoding="utf-8")
    (dist / "assets" / "app-123.js").write_text("console.log(1)", encoding="utf-8")
    (dist / "sw.js").write_text("self.addEventListener('push', () => {});", encoding="utf-8")
    return dist


def _client(dist: Path) -> TestClient:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    assert register_spa_static(app, dist) is True
    return TestClient(app)


def test_register_spa_static_skips_when_no_dist_exists(tmp_path: Path) -> None:
    app = FastAPI()
    assert register_spa_static(app, tmp_path / "missing") is False
    assert SpaStaticApp is not None


def test_root_and_client_routes_serve_index_with_no_cache(tmp_path: Path) -> None:
    client = _client(_dist(tmp_path))

    for path in ("/", "/settings/account", "/chat/abc12345", "/mobile/report-1"):
        response = client.get(path, headers={"Accept": "text/html"})

        assert response.status_code == 200, path
        assert response.headers["content-type"].startswith("text/html")
        assert response.headers["cache-control"] == "no-cache, no-store, must-revalidate"
        assert "<title>spa</title>" in response.text


def test_hashed_assets_are_immutable_and_sw_is_never_cached(tmp_path: Path) -> None:
    client = _client(_dist(tmp_path))

    asset = client.get("/assets/app-123.js")
    service_worker = client.get("/sw.js")

    assert asset.status_code == 200
    assert asset.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert asset.text == "console.log(1)"
    assert service_worker.status_code == 200
    assert service_worker.headers["cache-control"] == "no-cache, no-store, must-revalidate"


def test_missing_assets_and_backend_paths_return_json_404_not_the_shell(tmp_path: Path) -> None:
    client = _client(_dist(tmp_path))

    for path in ("/assets/missing.js", "/api/v1/missing", "/webui/missing", "/docs", "/v1/models"):
        response = client.get(path, headers={"Accept": "text/html"})

        assert response.status_code == 404, path
        assert response.headers["content-type"].startswith("application/json")
        assert "spa" not in response.text


def test_spa_fallback_rejects_non_read_requests_and_traversal(tmp_path: Path) -> None:
    client = _client(_dist(tmp_path))

    assert client.post("/settings/account").status_code == 404
    assert client.get("/assets/%2e%2e/%2e%2e/index.html", headers={"Accept": "text/html"}).status_code == 404


def test_non_html_fetch_of_a_client_route_does_not_receive_index(tmp_path: Path) -> None:
    client = _client(_dist(tmp_path))

    response = client.get("/settings/account", headers={"Accept": "application/json"})

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")
