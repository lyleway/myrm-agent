"""Integration tests for the evaluate-action-space API: what a draft agent costs in the model's context."""

from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from myrm_agent_harness.utils.token_estimation import estimate_tools_schema_tokens

from tests.support.builtin_tool_probes import Language, build_toggle_tools

_EMPTY_PREVIEW = {
    "inline_count": 0,
    "hidden_count": 0,
    "overflow_count": 0,
    "catalog_tokens": 0,
    "search_mounted": False,
}


@pytest.fixture
async def async_client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


async def _evaluate(
    client: AsyncClient,
    *,
    builtin: list[str] | None = None,
    mcp: list[str] | None = None,
    locale: str | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "skill_ids": [],
        "skill_configs": {},
        "mcp_servers": mcp or [],
        "enabled_builtin_tools": builtin or [],
    }
    if locale is not None:
        payload["locale"] = locale
    response = await client.post("/api/agents/evaluate-action-space", json=payload)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["success"] is True
    result: dict[str, object] = body["data"]
    return result


def _measured(toggle_id: str, language: Language) -> dict[str, object]:
    return {"id": toggle_id, "tokens": estimate_tools_schema_tokens(build_toggle_tools(toggle_id, language))}


@pytest.mark.asyncio
@pytest.mark.parametrize(("locale", "language"), [("en", "en"), ("zh-CN", "zh"), (None, "en")])
async def test_tool_costs_are_the_measured_size_of_the_switched_on_tools(
    async_client: AsyncClient, locale: str | None, language: Language
) -> None:
    """Each switched-on toggle is priced at the size of its real tool definitions, largest first."""
    result = await _evaluate(async_client, builtin=["planning", "web_search", "browser"], locale=locale)

    assert result["tool_costs"] == [
        _measured("browser", language),
        _measured("web_search", language),
        _measured("planning", language),
    ]


@pytest.mark.asyncio
async def test_the_answer_carries_no_invented_score(async_client: AsyncClient) -> None:
    result = await _evaluate(async_client, builtin=["web_search"], mcp=["github"])

    assert set(result) == {"tool_costs", "mcp_server_count", "catalog_preview"}


@pytest.mark.asyncio
async def test_mcp_servers_are_counted_not_priced(async_client: AsyncClient) -> None:
    """A server's tool definitions are known only when it answers, so it adds a count and no tokens."""
    result = await _evaluate(async_client, mcp=["github", "jira", "github"])

    assert result["mcp_server_count"] == 2
    assert result["tool_costs"] == []


@pytest.mark.asyncio
async def test_an_agent_with_nothing_switched_on_costs_nothing(async_client: AsyncClient) -> None:
    result = await _evaluate(async_client)

    assert result == {"tool_costs": [], "mcp_server_count": 0, "catalog_preview": _EMPTY_PREVIEW}


@pytest.mark.asyncio
async def test_the_skill_preview_is_built_from_the_selected_skills(
    async_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The preview numbers have their own tests (`test_build_catalog_preview.py`); here only the wiring is checked."""
    preview = {"inline_count": 1, "hidden_count": 1, "overflow_count": 0, "catalog_tokens": 321, "search_mounted": True}
    preview_inputs: list[tuple[list[str], dict[str, dict[str, object]]]] = []

    async def _build_preview(skill_ids: list[str], skill_configs: dict[str, dict[str, object]]) -> dict[str, int | bool]:
        preview_inputs.append((skill_ids, skill_configs))
        return preview

    monkeypatch.setattr("app.api.agents.agent_extras._build_catalog_preview", _build_preview)
    payload = {
        "skill_ids": ["skill-core", "skill-side"],
        "skill_configs": {"skill-core": {"is_core": True}, "skill-side": {"is_core": False}},
        "mcp_servers": [],
        "enabled_builtin_tools": [],
    }

    response = await async_client.post("/api/agents/evaluate-action-space", json=payload)

    assert response.status_code == 200, response.text
    assert response.json()["data"]["catalog_preview"] == preview
    assert preview_inputs == [(payload["skill_ids"], payload["skill_configs"])]
