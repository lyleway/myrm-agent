"""A call of a skill the host answers itself (an OpenAPI service) through the MCP skill proxy.

The proxy validates the call like an MCP call (unknown tool, missing required argument), then hands it to the skill's
invoker under the outer time bound of the skill's config, and never touches an MCP connection.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Iterator, Mapping
from unittest.mock import AsyncMock, patch

import pytest

from myrm_agent_harness.agent.skills.mcp import proxy_service as proxy_service_module
from myrm_agent_harness.agent.skills.mcp.proxy_service import MCPSkillProxyService
from myrm_agent_harness.agent.skills.mcp.skill_set import McpSkillSet
from myrm_agent_harness.backends.skills.types import MCPSkillData, SkillMetadata
from myrm_agent_harness.toolkits.openapi_bridge import OpenAPIHttpError

_TOOL = "mcp__shop__getOrder"


class _Invoker:
    """Records what it is asked and answers (or fails) as scripted."""

    def __init__(self, outcome: object | Exception = None) -> None:
        self.outcome = outcome
        self.calls: list[tuple[str, dict[str, object]]] = []

    async def __call__(self, tool_name: str, arguments: Mapping[str, object]) -> object:
        self.calls.append((tool_name, dict(arguments)))
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def _skill(invoker: _Invoker, *, timeout: float = 42.0) -> SkillMetadata:
    return SkillMetadata(
        name="mcp_shop_skill",
        description="shop",
        mcp=MCPSkillData(
            server="shop",
            tools=[_TOOL],
            config=[{"name": "shop", "type": "openapi", "execute_timeout": timeout}],
            tool_schemas={
                _TOOL: {
                    "inputSchema": {
                        "type": "object",
                        "properties": {"id": {"type": "string"}, "verbose": {"type": "boolean"}},
                        "required": ["id"],
                    }
                }
            },
            invoker=invoker,
        ),
    )


def _proxy(skill: SkillMetadata) -> MCPSkillProxyService:
    return MCPSkillProxyService(McpSkillSet.of([skill]))


@pytest.fixture(autouse=True)
def _no_mcp_connection() -> Iterator[AsyncMock]:
    """A hosted call must never reach for an MCP connection."""
    manager = AsyncMock(side_effect=AssertionError("a hosted call opened an MCP connection"))
    with patch("myrm_agent_harness.toolkits.mcp.connection_manager.get_mcp_connection_manager", manager):
        yield manager


class TestAHostedCallIsAnswered:
    async def test_the_invoker_gets_the_tool_name_and_the_arguments_and_its_answer_is_the_result(self):
        invoker = _Invoker({"id": "7", "total": 12})

        result = await _proxy(_skill(invoker)).invoke_tool("mcp_shop_skill", "getOrder", {"id": "7"})

        assert result == {"id": "7", "total": 12}
        assert invoker.calls == [(_TOOL, {"id": "7"})]

    async def test_an_empty_answer_is_returned_as_is(self):
        assert await _proxy(_skill(_Invoker(None))).invoke_tool("mcp_shop_skill", "getOrder", {"id": "7"}) is None

    async def test_a_failure_is_raised_to_the_script_not_returned(self):
        failure = OpenAPIHttpError(404, "Not Found", '{"error": "no such order"}')

        with pytest.raises(OpenAPIHttpError, match="HTTP 404 Not Found"):
            await _proxy(_skill(_Invoker(failure))).invoke_tool("mcp_shop_skill", "getOrder", {"id": "7"})

    async def test_every_call_is_made_for_real(self):
        invoker = _Invoker({"n": 1})
        proxy = _proxy(_skill(invoker))

        await proxy.invoke_tool("mcp_shop_skill", "getOrder", {"id": "7"})
        await proxy.invoke_tool("mcp_shop_skill", "getOrder", {"id": "7"})

        assert len(invoker.calls) == 2


class TestAHostedCallIsValidatedFirst:
    async def test_a_missing_required_argument_is_refused_with_the_signature_and_never_invoked(self):
        invoker = _Invoker({"n": 1})

        with pytest.raises(ValueError, match=r"Missing required argument\(s\): id.*getOrder\(\*, id:string"):
            await _proxy(_skill(invoker)).invoke_tool("mcp_shop_skill", "getOrder", {"verbose": True})

        assert invoker.calls == []

    async def test_an_unknown_function_names_its_nearest_neighbours_and_is_never_invoked(self):
        invoker = _Invoker({"n": 1})

        with pytest.raises(RuntimeError, match="Closest names: getOrder"):
            await _proxy(_skill(invoker)).invoke_tool("mcp_shop_skill", "getOrdr", {"id": "7"})

        assert invoker.calls == []


class TestAHostedCallIsBounded:
    async def test_the_outer_bound_is_the_limit_of_the_skills_config(self, monkeypatch: pytest.MonkeyPatch):
        seen: list[tuple[list[float], str]] = []

        async def backstop(call: Awaitable[object], *, execute_timeouts: list[float], label: str) -> object:
            seen.append((execute_timeouts, label))
            return await call

        monkeypatch.setattr(proxy_service_module, "call_within_backstop", backstop)

        await _proxy(_skill(_Invoker({"n": 1}), timeout=42.0)).invoke_tool("mcp_shop_skill", "getOrder", {"id": "7"})

        assert seen == [([42.0], f"shop.{_TOOL}")]

    async def test_a_host_that_never_answers_raises_a_named_timeout(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr("myrm_agent_harness.agent.skills.mcp.call_backstop.BACKSTOP_MARGIN_SECONDS", 0.0)

        class _Silent:
            async def __call__(self, tool_name: str, arguments: Mapping[str, object]) -> object:
                await asyncio.sleep(30)
                return None

        skill = _skill(_Invoker())
        assert skill.mcp is not None
        skill.mcp.invoker = _Silent()
        skill.mcp.config = [{"name": "shop", "type": "openapi", "execute_timeout": 0.05}]

        with pytest.raises(TimeoutError, match="shop"):
            await _proxy(skill).invoke_tool("mcp_shop_skill", "getOrder", {"id": "7"})
