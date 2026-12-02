"""Unit tests for MCPSkillProxyService validation, parsing, and invoke paths."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.agent.skills.mcp.cache_policy import get_cache_buckets, make_cache_key
from myrm_agent_harness.agent.skills.mcp.proxy_service import (
    MCPSkillProxyService,
    _missing_required_params_error,
    _resolve_mcp_input_schema,
)
from myrm_agent_harness.agent.skills.mcp.skill_set import McpSkillSet
from myrm_agent_harness.backends.skills.types import MCPSkillData, SkillMetadata
from myrm_agent_harness.toolkits.mcp.config import MCPConfig, mcp_config_to_runtime_dict

if TYPE_CHECKING:
    from collections.abc import Iterator


class _Provider:
    """An MCP auth provider; the proxy service only has to carry it."""

    async def get_auth_headers(self, server_name: str, server_url: str) -> dict[str, str]:
        return {"Authorization": "Bearer live"}


@pytest.fixture(autouse=True)
def _clear_result_cache() -> Iterator[None]:
    get_cache_buckets().clear()
    yield
    get_cache_buckets().clear()


def _proxy(*skills: SkillMetadata) -> MCPSkillProxyService:
    """A proxy that serves exactly ``skills``, as the IPC server builds one for the agent it serves."""
    return MCPSkillProxyService(McpSkillSet.of(skills))


@pytest.fixture
def mcp_skill_meta() -> SkillMetadata:
    return SkillMetadata(
        name="mcp_test_skill",
        description="Test MCP skill",
        mcp=MCPSkillData(
            server="test-server",
            tools=["create_issue", "ping"],
            config=[{"name": "test-server", "type": "stdio", "command": "echo"}],
            tool_schemas={
                "create_issue": {
                    "description": "Create issue",
                    "inputSchema": {
                        "type": "object",
                        "properties": {"title": {"type": "string"}},
                        "required": ["title"],
                    },
                },
                "ping": {
                    "description": "Ping",
                    "inputSchema": {"type": "object", "properties": {}},
                },
            },
        ),
    )


class TestResolveMcpInputSchema:
    def test_missing_input_schema_returns_empty(self) -> None:
        assert _resolve_mcp_input_schema({}) == {}

    def test_dict_input_schema(self) -> None:
        schema = {"type": "object", "properties": {"q": {"type": "string"}}}
        assert _resolve_mcp_input_schema({"inputSchema": schema}) == schema

    def test_pydantic_model_input_schema(self) -> None:
        model = MagicMock()
        model.model_json_schema.return_value = {"type": "object"}
        assert _resolve_mcp_input_schema({"inputSchema": model}) == {"type": "object"}


class TestMissingRequiredParamsErrorExtended:
    def test_no_schema_entry_returns_none(self) -> None:
        assert _missing_required_params_error("ping", {}, None) is None

    def test_malformed_schema_returns_none(self) -> None:
        assert _missing_required_params_error("ping", {}, {"inputSchema": object()}) is None


class TestMCPSkillProxyServiceInvoke:
    def test_make_cache_key_isolated_by_session(self) -> None:
        key_a = make_cache_key("s1", "server", "tool", {"a": 1})
        key_b = make_cache_key("s1", "server", "tool", {"a": 1})
        key_c = make_cache_key("s2", "server", "tool", {"a": 1})
        assert key_a == key_b
        assert key_a != key_c, "cache keys must not be shared across sessions"

    @pytest.mark.parametrize(
        ("first", "second"),
        [
            (("s", "a.b", "c"), ("s", "a", "b.c")),
            (("s.a", "b", "c"), ("s", "a.b", "c")),
            (("s", "a", "b:c"), ("s", "a.b", "c")),
        ],
    )
    def test_make_cache_key_parts_do_not_borrow_each_others_dots(
        self, first: tuple[str, str, str], second: tuple[str, str, str]
    ) -> None:
        """Server and tool names may hold dots, so a longer server plus a shorter tool is not a shorter server plus a longer tool."""
        assert make_cache_key(*first, {"a": 1}) != make_cache_key(*second, {"a": 1})

    def test_make_cache_key_ignores_argument_order_only(self) -> None:
        assert make_cache_key("s", "srv", "t", {"a": 1, "b": 2}) == make_cache_key("s", "srv", "t", {"b": 2, "a": 1})
        assert make_cache_key("s", "srv", "t", {"a": 1}) != make_cache_key("s", "srv", "t", {"a": 2})

    @pytest.mark.asyncio
    async def test_mutating_tool_is_never_cached(self, mcp_skill_meta: SkillMetadata) -> None:
        """A write tool must hit the server every call; caching would swallow the effect."""
        service = _proxy(mcp_skill_meta)

        mock_conn = MagicMock()
        mock_conn.call = AsyncMock(return_value=({"type": "text", "text": "created"}, None))
        mock_manager = MagicMock()
        mock_manager.get_connection = AsyncMock(return_value=mock_conn)

        with patch(
            "myrm_agent_harness.toolkits.mcp.connection_manager.get_mcp_connection_manager",
            AsyncMock(return_value=mock_manager),
        ):
            await service.invoke_tool("mcp_test_skill", "create_issue", {"title": "bug"}, session_id="s1")
            await service.invoke_tool("mcp_test_skill", "create_issue", {"title": "bug"}, session_id="s1")

        assert mock_conn.call.await_count == 2

    @pytest.mark.asyncio
    async def test_explicit_cacheable_tool_is_cached(self, mcp_skill_meta: SkillMetadata) -> None:
        """A stable tool is cached only when the server config opts it in explicitly."""
        assert mcp_skill_meta.mcp is not None
        mcp_skill_meta.mcp.config = [
            {
                "name": "test-server",
                "type": "stdio",
                "command": "echo",
                "cache_ttl_seconds": 60,
                "cacheable_tools": ["ping"],
            }
        ]
        service = _proxy(mcp_skill_meta)

        mock_conn = MagicMock()
        mock_conn.call = AsyncMock(return_value=({"type": "text", "text": "pong"}, None))
        mock_manager = MagicMock()
        mock_manager.get_connection = AsyncMock(return_value=mock_conn)

        with patch(
            "myrm_agent_harness.toolkits.mcp.connection_manager.get_mcp_connection_manager",
            AsyncMock(return_value=mock_manager),
        ):
            first = await service.invoke_tool("mcp_test_skill", "ping", {}, session_id="s1")
            second = await service.invoke_tool("mcp_test_skill", "ping", {}, session_id="s1")

        assert first == second == "pong"
        assert mock_conn.call.await_count == 1

    @pytest.mark.asyncio
    async def test_write_invalidates_cached_read_results(self, mcp_skill_meta: SkillMetadata) -> None:
        """A successful write must not leave an earlier list/detail result stale."""
        assert mcp_skill_meta.mcp is not None
        mcp_skill_meta.mcp.config = [
            {
                "name": "test-server",
                "type": "stdio",
                "command": "echo",
                "cache_ttl_seconds": 60,
                "cacheable_tools": ["ping"],
            }
        ]
        service = _proxy(mcp_skill_meta)

        mock_conn = MagicMock()
        mock_conn.call = AsyncMock(return_value=({"type": "text", "text": "pong"}, None))
        mock_manager = MagicMock()
        mock_manager.get_connection = AsyncMock(return_value=mock_conn)

        with patch(
            "myrm_agent_harness.toolkits.mcp.connection_manager.get_mcp_connection_manager",
            AsyncMock(return_value=mock_manager),
        ):
            await service.invoke_tool("mcp_test_skill", "ping", {}, session_id="s1")
            await service.invoke_tool("mcp_test_skill", "ping", {}, session_id="s1")
            assert mock_conn.call.await_count == 1
            await service.invoke_tool("mcp_test_skill", "create_issue", {"title": "bug"}, session_id="s1")
            await service.invoke_tool("mcp_test_skill", "ping", {}, session_id="s1")

        assert mock_conn.call.await_count == 3

    @pytest.mark.asyncio
    async def test_zero_cache_ttl_disables_the_cache(self, mcp_skill_meta: SkillMetadata) -> None:
        """An explicit TTL of zero must disable caching, even for an allowlisted tool."""
        assert mcp_skill_meta.mcp is not None
        mcp_skill_meta.mcp.config = [
            {
                "name": "test-server",
                "type": "stdio",
                "command": "echo",
                "cache_ttl_seconds": 0,
                "cacheable_tools": ["ping"],
            }
        ]
        service = _proxy(mcp_skill_meta)

        mock_conn = MagicMock()
        mock_conn.call = AsyncMock(return_value=({"type": "text", "text": "pong"}, None))
        mock_manager = MagicMock()
        mock_manager.get_connection = AsyncMock(return_value=mock_conn)

        with patch(
            "myrm_agent_harness.toolkits.mcp.connection_manager.get_mcp_connection_manager",
            AsyncMock(return_value=mock_manager),
        ):
            await service.invoke_tool("mcp_test_skill", "ping", {}, session_id="s1")
            await service.invoke_tool("mcp_test_skill", "ping", {}, session_id="s1")

        assert mock_conn.call.await_count == 2

    @pytest.mark.asyncio
    async def test_cacheable_tool_is_cached_per_session(self, mcp_skill_meta: SkillMetadata) -> None:
        """An allowlisted tool may be memoized, but only inside its own session."""
        assert mcp_skill_meta.mcp is not None
        mcp_skill_meta.mcp.config = [
            {
                "name": "test-server",
                "type": "stdio",
                "command": "echo",
                "cache_ttl_seconds": 60,
                "cacheable_tools": ["ping"],
            }
        ]
        service = _proxy(mcp_skill_meta)

        mock_conn = MagicMock()
        mock_conn.call = AsyncMock(return_value=({"type": "text", "text": "pong"}, None))
        mock_manager = MagicMock()
        mock_manager.get_connection = AsyncMock(return_value=mock_conn)

        with patch(
            "myrm_agent_harness.toolkits.mcp.connection_manager.get_mcp_connection_manager",
            AsyncMock(return_value=mock_manager),
        ):
            first = await service.invoke_tool("mcp_test_skill", "ping", {}, session_id="s1")
            second = await service.invoke_tool("mcp_test_skill", "ping", {}, session_id="s1")
            other = await service.invoke_tool("mcp_test_skill", "ping", {}, session_id="s2")

        assert first == second == other == "pong"
        assert mock_conn.call.await_count == 2, "same-session hit should reuse; another session must re-call"

    @pytest.mark.asyncio
    async def test_missing_required_argument_raises_without_calling_the_server(
        self, mcp_skill_meta: SkillMetadata
    ) -> None:
        """A script must get an exception, not an error-shaped dict it would treat as the result."""
        service = _proxy(mcp_skill_meta)

        mock_conn = MagicMock()
        mock_conn.call = AsyncMock()
        mock_manager = MagicMock()
        mock_manager.get_connection = AsyncMock(return_value=mock_conn)

        with (
            patch(
                "myrm_agent_harness.toolkits.mcp.connection_manager.get_mcp_connection_manager",
                AsyncMock(return_value=mock_manager),
            ),
            pytest.raises(ValueError, match=r"Missing required argument\(s\): title") as excinfo,
        ):
            await service.invoke_tool("mcp_test_skill", "create_issue", {})

        assert "create_issue(*, title:string" in str(excinfo.value), "signature must be copy-pasteable into the script"
        assert "tool_call" not in str(excinfo.value), "PTC scripts have no tool_call/arguments"
        mock_conn.call.assert_not_called()

    @pytest.mark.asyncio
    async def test_invoke_tool_success_path(self, mcp_skill_meta: SkillMetadata) -> None:
        service = _proxy(mcp_skill_meta)

        mock_conn = MagicMock()
        mock_conn.call = AsyncMock(return_value=({"type": "text", "text": "pong"}, None))
        mock_manager = MagicMock()
        mock_manager.get_connection = AsyncMock(return_value=mock_conn)

        with patch(
            "myrm_agent_harness.toolkits.mcp.connection_manager.get_mcp_connection_manager",
            AsyncMock(return_value=mock_manager),
        ):
            result = await service.invoke_tool("mcp_test_skill", "ping", {})

        assert result == "pong"

    @pytest.mark.asyncio
    async def test_invoke_tool_skill_not_found(self) -> None:
        service = _proxy()
        with pytest.raises(RuntimeError, match="Skill not found"):
            await service.invoke_tool("missing_skill", "ping", {})

    @pytest.mark.asyncio
    async def test_invoke_tool_not_mcp_skill(self) -> None:
        """A skill without MCP data is not in the set at all, so a script cannot reach it through the proxy."""
        service = _proxy(SkillMetadata(name="plain_skill", description="Not MCP"))
        with pytest.raises(RuntimeError, match="Skill not found: plain_skill"):
            await service.invoke_tool("plain_skill", "ping", {})

    @pytest.mark.asyncio
    async def test_invoke_tool_tool_not_found(self, mcp_skill_meta: SkillMetadata) -> None:
        service = _proxy(mcp_skill_meta)
        with pytest.raises(RuntimeError, match="Tool 'missing' not found"):
            await service.invoke_tool("mcp_test_skill", "missing", {})

    @pytest.mark.asyncio
    async def test_unknown_tool_error_names_the_closest_callable_not_the_first_five(
        self, mcp_skill_meta: SkillMetadata
    ) -> None:
        """The target tool sits behind several others; listing the catalog head would hide it."""
        assert mcp_skill_meta.mcp is not None
        decoys = [f"decoy_tool_{i}" for i in range(8)]
        mcp_skill_meta.mcp.tools = [*decoys, "get_pod_logs"]
        service = _proxy(mcp_skill_meta)

        with pytest.raises(RuntimeError, match=r"Closest names: get_pod_logs"):
            await service.invoke_tool("mcp_test_skill", "getPodLog", {})

    def test_convert_skill_meta_config_dict_and_model(self, mcp_skill_meta: SkillMetadata) -> None:
        service = _proxy()
        configs = service._convert_skill_meta_config(mcp_skill_meta)
        assert len(configs) == 1
        assert isinstance(configs[0], MCPConfig)

        assert mcp_skill_meta.mcp is not None
        mcp_skill_meta.mcp.config = [MCPConfig(name="test-server", type="stdio", command="echo")]
        configs_model = service._convert_skill_meta_config(mcp_skill_meta)
        assert configs_model[0].command == "echo"

    def test_convert_skill_meta_config_keeps_the_auth_provider(self, mcp_skill_meta: SkillMetadata) -> None:
        """A pooled session asks the provider as its requests go out, so the provider must survive the rebuild for PTC."""
        provider = _Provider()
        source = MCPConfig(name="test-server", type="sse", url="https://mcp.example/sse", auth_provider=provider)
        object.__setattr__(source, "_injected_auth_headers", {"Authorization": "Bearer stale"})
        assert mcp_skill_meta.mcp is not None
        mcp_skill_meta.mcp.config = [mcp_config_to_runtime_dict(source)]

        rebuilt = _proxy()._convert_skill_meta_config(mcp_skill_meta)[0]

        assert rebuilt.auth_provider is provider
        assert not hasattr(rebuilt, "_injected_auth_headers")

    def test_convert_skill_meta_config_missing_raises(self) -> None:
        service = _proxy()
        skill = SkillMetadata(
            name="bad",
            description="bad",
            mcp=MCPSkillData(server="s", tools=[], config=[]),
        )
        with pytest.raises(RuntimeError, match="mcp_config not found"):
            service._convert_skill_meta_config(skill)
