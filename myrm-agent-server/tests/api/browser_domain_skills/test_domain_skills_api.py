"""Integration tests for the browser domain skills read API.

Covers the list endpoint over the ASGI transport (no network) and pins the API surface to that single read route:
the builtin skills are code-defined, so no route can create, update or remove one.
"""

from __future__ import annotations

import pytest
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient

from app.api.browser_domain_skills.router import router as domain_skills_router
from tests.support.minimal_app import build_minimal_app

API_PREFIX = "/api/v1"


@pytest.fixture
def domain_skills_app():
    return build_minimal_app(preset="browser_domain_skills")


@pytest.mark.asyncio
async def test_list_domain_skills_returns_builtin(domain_skills_app) -> None:
    """The builtin x-com skill is listed with its domains and tools."""
    async with AsyncClient(
        transport=ASGITransport(app=domain_skills_app),
        base_url="http://test",
    ) as ac:
        resp = await ac.get(f"{API_PREFIX}/browser/domain-skills")
        assert resp.status_code == 200
        data = resp.json()
        assert isinstance(data, list)
        x_com = next(s for s in data if s["id"] == "x-com")
        assert "x.com" in x_com["domains"] or "twitter.com" in x_com["domains"]
        assert isinstance(x_com["python_tools"], dict)
        assert "get_timeline_posts" in x_com["python_tools"]


def test_the_router_exposes_only_the_list_endpoint() -> None:
    """The builtin skills are code-defined, so the router has one read route and no route that could change them."""
    surface = {
        (method, route.path)
        for route in domain_skills_router.routes
        if isinstance(route, APIRoute)
        for method in route.methods or set()
    }
    assert surface == {("GET", "/domain-skills")}
