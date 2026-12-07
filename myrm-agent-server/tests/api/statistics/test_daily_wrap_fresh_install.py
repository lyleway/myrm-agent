"""The daily wrap on an instance without a model provider says the lite model is missing instead of failing.

``load_user_configs`` resolves the default model eagerly and refuses while no provider is configured, which is the state
of every fresh install. The wrap card reads ``reason`` to point the user at the model settings, so both routes answer
200 with ``lite_model_not_configured`` rather than the catch-all 500.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from tests.support.minimal_app import build_minimal_app

_SESSIONS = [{"title": "Code Review", "action_mode": "chat", "total_tokens": 5000, "total_usd": 0.01}]
_ROUTES = [
    ("GET", "/api/v1/statistics/daily-wrap"),
    ("POST", "/api/v1/statistics/daily-wrap/regenerate"),
]


class _EmptyConfigSession:
    """Stands in for ``get_session()`` on a database whose ``UserConfig`` table has no rows."""

    async def __aenter__(self) -> "_EmptyConfigSession":
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def execute(self, statement: object) -> MagicMock:
        result = MagicMock()
        result.scalars.return_value.all.return_value = []
        return result


@contextmanager
def _day_with_activity_on_a_fresh_install() -> Iterator[None]:
    from app.core.channel_bridge.config_cache import invalidate_user_configs_cache

    invalidate_user_configs_cache()
    try:
        with (
            patch("app.api.statistics.daily_wrap._fetch_sessions", new_callable=AsyncMock, return_value=_SESSIONS),
            patch("app.api.statistics.daily_wrap._fetch_approvals", new_callable=AsyncMock, return_value=[]),
            patch("app.api.statistics.daily_wrap._fetch_cron_runs", new_callable=AsyncMock, return_value=[]),
            patch("app.api.statistics.daily_wrap._fetch_kanban_events", new_callable=AsyncMock, return_value=[]),
            patch("app.database.connection.get_session", lambda: _EmptyConfigSession()),
        ):
            yield
    finally:
        invalidate_user_configs_cache()


@pytest.fixture()
async def client() -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=build_minimal_app(preset="statistics"))
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest.mark.asyncio
@pytest.mark.parametrize(("method", "route"), _ROUTES)
async def test_a_fresh_install_reports_the_lite_model_as_not_configured(client: AsyncClient, method: str, route: str) -> None:
    with _day_with_activity_on_a_fresh_install():
        response = await client.request(method, route, params={"date": "2026-06-12"})

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["reason"] == "lite_model_not_configured"
    assert data["summary"] is None
