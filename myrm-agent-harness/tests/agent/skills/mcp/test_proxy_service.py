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
    get_mcp_skill_proxy_service,
    handle_mcp_invoke,
)
from myrm_agent_harness.agent.skills.runtime.registry import skill_registry
from myrm_agent_harness.backends.skills.types import MCPSkillData, SkillMetadata
from myrm_agent_harness.toolkits.mcp.config import MCPConfig, mcp_config_to_runtime_dict

if TYPE_CHECKING:
    from collections.abc import Iterator


class _Provider:
    """An MCP auth provider; the proxy service only has to carry it."""

    async def get_auth_headers(self, server_name: str, server_url: str) -> dict[str, str]:
        return {"Authorization": "Bearer live"}


@pytest.fixture(autouse=True)
def _clear_skill_registry() -> Iterator[None]:
    skill_registry.clear()
    get_cache_buckets().clear()
    yield
    skill_registry.clear()
    get_cache_buckets().clear()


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


class TestMCPSkillProxyServiceParse:
    def test_parse_text_dict_extracts_json(self) -> None:
        service = MCPSkillProxyService()
        raw = {"type": "text", "text": '{"ok": true}'}
        assert service.parse_mcp_result(raw) == {"ok": True}

    def test_parse_tuple_content(self) -> None:
        service = MCPSkillProxyService()
        raw = ([{"type": "text", "text": "hello"}], None)
        assert service.parse_mcp_result(raw) == "hello"

    def test_parse_string_list(self) -> None:
        service = MCPSkillProxyService()
        assert service.parse_mcp_result(['{"a": 1}']) == {"a": 1}

    def test_parse_plain_string(self) -> None:
        service = MCPSkillProxyService()
        assert service.parse_mcp_result("plain") == "plain"

    def test_parse_untrusted_envelope_string_for_ptc(self) -> None:
        from myrm_agent_harness.core.security.detection.content_boundary import (
            wrap_untrusted,
        )

        service = MCPSkillProxyService()
        wrapped = wrap_untrusted("2026-08-05", source="mcp:get_current_date")
        assert service.parse_mcp_result(wrapped) == "2026-08-05"

    def test_parse_untrusted_envelope_json_for_ptc(self) -> None:
        from myrm_agent_harness.core.security.detection.content_boundary import (
            wrap_untrusted,
        )

        service = MCPSkillProxyService()
        wrapped = wrap_untrusted('[{"station_code":"VNP"}]', source="mcp:stations")
        assert service.parse_mcp_result(wrapped) == [{"station_code": "VNP"}]

    def test_extract_non_dict_passthrough(self) -> None:
        service = MCPSkillProxyService()
        assert service._extract_text_content(42) == 42


class TestMCPSkillProxyServiceInvoke:
    def test_make_cache_key_isolated_by_session(self) -> None:
        key_a = make_cache_key("s1", "server", "tool", {"a": 1})
        key_b = make_cache_key("s1", "server", "tool", {"a": 1})
        key_c = make_cache_key("s2", "server", "tool", {"a": 1})
        assert key_a == key_b
        assert key_a != key_c, "cache keys must not be shared across sessions"

    @pytest.mark.asyncio
    async def test_mutating_tool_is_never_cached(self, mcp_skill_meta: SkillMetadata) -> None:
        """A write tool must hit the server every call; caching would swallow the effect."""
        service = MCPSkillProxyService()
        skill_registry.register(mcp_skill_meta)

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
        service = MCPSkillProxyService()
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
        skill_registry.register(mcp_skill_meta)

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
        service = MCPSkillProxyService()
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
        skill_registry.register(mcp_skill_meta)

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
        service = MCPSkillProxyService()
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
        skill_registry.register(mcp_skill_meta)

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
        service = MCPSkillProxyService()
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
        skill_registry.register(mcp_skill_meta)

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
        service = MCPSkillProxyService()
        skill_registry.register(mcp_skill_meta)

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
        service = MCPSkillProxyService()
        skill_registry.register(mcp_skill_meta)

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
        service = MCPSkillProxyService()
        with pytest.raises(RuntimeError, match="Skill not found"):
            await service.invoke_tool("missing_skill", "ping", {})

    @pytest.mark.asyncio
    async def test_invoke_tool_not_mcp_skill(self) -> None:
        service = MCPSkillProxyService()
        skill_registry.register(SkillMetadata(name="plain_skill", description="Not MCP"))
        with pytest.raises(RuntimeError, match="not an MCP skill"):
            await service.invoke_tool("plain_skill", "ping", {})

    @pytest.mark.asyncio
    async def test_invoke_tool_tool_not_found(self, mcp_skill_meta: SkillMetadata) -> None:
        service = MCPSkillProxyService()
        skill_registry.register(mcp_skill_meta)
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
        skill_registry.register(mcp_skill_meta)

        with pytest.raises(RuntimeError, match=r"Closest names: get_pod_logs"):
            await MCPSkillProxyService().invoke_tool("mcp_test_skill", "getPodLog", {})

    def test_convert_skill_meta_config_dict_and_model(self, mcp_skill_meta: SkillMetadata) -> None:
        service = MCPSkillProxyService()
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

        rebuilt = MCPSkillProxyService()._convert_skill_meta_config(mcp_skill_meta)[0]

        assert rebuilt.auth_provider is provider
        assert not hasattr(rebuilt, "_injected_auth_headers")

    def test_convert_skill_meta_config_missing_raises(self) -> None:
        service = MCPSkillProxyService()
        skill = SkillMetadata(
            name="bad",
            description="bad",
            mcp=MCPSkillData(server="s", tools=[], config=[]),
        )
        with pytest.raises(RuntimeError, match="mcp_config not found"):
            service._convert_skill_meta_config(skill)


class TestProxyServiceSingleton:
    def test_get_mcp_skill_proxy_service_singleton(self) -> None:
        import myrm_agent_harness.agent.skills.mcp.proxy_service as mod

        mod._service = None
        first = get_mcp_skill_proxy_service()
        second = get_mcp_skill_proxy_service()
        assert first is second
        mod._service = None

    @pytest.mark.asyncio
    async def test_handle_mcp_invoke_success(self, mcp_skill_meta: SkillMetadata) -> None:
        skill_registry.register(mcp_skill_meta)
        service = get_mcp_skill_proxy_service()
        get_cache_buckets().default.clear()

        with patch.object(service, "invoke_tool", AsyncMock(return_value="ok")):
            result = await handle_mcp_invoke("mcp_test_skill", "ping", {})

        assert result["success"] is True
        assert result["result"] == "ok"

    @pytest.mark.asyncio
    async def test_handle_mcp_invoke_failure(self) -> None:
        service = get_mcp_skill_proxy_service()
        with patch.object(service, "invoke_tool", AsyncMock(side_effect=RuntimeError("boom"))):
            result = await handle_mcp_invoke("missing", "ping", {})
        assert result["success"] is False
        assert "RuntimeError" in str(result.get("error"))
