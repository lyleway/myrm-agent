"""Tests for non-recoverable (config/auth) terminal error early-stop.

Covers:
1. classify_terminal_error() pure classification logic (terminal_errors) — family-scoped
2. register_terminal_error() files the category of a ToolError or typed exception, and nothing else;
   register_config_or_auth_error() files the typed failures only
3. handle_execution_error() registers terminal errors on config/auth failures
4. check_circuit_breaker() blocks only the tools whose name says they depend on the failed resource
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.messages import ToolMessage

from myrm_agent_harness.agent.middlewares._session_context import get_terminal_errors
from myrm_agent_harness.agent.middlewares.terminal_errors import (
    TERMINAL_CONFIG_OR_AUTH,
    classify_terminal_error,
    register_config_or_auth_error,
    register_terminal_error,
)
from myrm_agent_harness.toolkits.web_search.core.exceptions import (
    AllQueriesFailedError,
    ErrorContext,
    SearchAPIError,
    SearchConfigError,
)
from myrm_agent_harness.utils.errors import ToolError, ToolErrorCategory

CONFIG_OR_AUTH_SEARCH = f"{TERMINAL_CONFIG_OR_AUTH}:search"
CONFIG_OR_AUTH_BROWSER = f"{TERMINAL_CONFIG_OR_AUTH}:browser"


# ---------------------------------------------------------------------------
# 1. classify_terminal_error pure function
# ---------------------------------------------------------------------------


class TestClassifyTerminalError:
    def test_search_config_error_classified_as_search_family(self) -> None:
        err = SearchConfigError("volcengine_doubao search requires API key configuration", config_key="api_key")
        assert classify_terminal_error(err) == CONFIG_OR_AUTH_SEARCH

    def test_search_api_401_classified_as_search_family(self) -> None:
        ctx = ErrorContext(query="hello", status_code=401, error_code="UNAUTHORIZED")
        err = SearchAPIError("Invalid API key", context=ctx)
        assert classify_terminal_error(err) == CONFIG_OR_AUTH_SEARCH

    def test_search_api_403_classified_as_search_family(self) -> None:
        ctx = ErrorContext(query="hello", status_code=403, error_code="FORBIDDEN")
        err = SearchAPIError("Access denied", context=ctx)
        assert classify_terminal_error(err) == CONFIG_OR_AUTH_SEARCH

    def test_search_api_retryable_status_not_classified(self) -> None:
        ctx = ErrorContext(query="hello", status_code=429, error_code="RATE_LIMITED", retryable=True)
        err = SearchAPIError("Rate limited", context=ctx)
        assert classify_terminal_error(err) is None

    def test_search_api_5xx_not_classified(self) -> None:
        ctx = ErrorContext(query="hello", status_code=500, error_code="INTERNAL")
        err = SearchAPIError("Provider internal error", context=ctx)
        assert classify_terminal_error(err) is None

    def test_search_api_no_status_not_classified(self) -> None:
        err = SearchAPIError("Search provider chain is empty")
        assert classify_terminal_error(err) is None

    @pytest.mark.parametrize(
        "context",
        [
            ErrorContext(query="q", status_code=401, error_code="SearchAPIError"),
            ErrorContext(query="q", status_code=403, error_code="SearchAPIError"),
            ErrorContext(query="q", error_code="SearchConfigError"),
        ],
        ids=["401", "403", "missing_key"],
    )
    def test_a_search_that_ended_on_a_credential_or_configuration_failure_is_classified(
        self, context: ErrorContext
    ) -> None:
        err = AllQueriesFailedError("Web search failed", primary_context=context)
        assert classify_terminal_error(err) == CONFIG_OR_AUTH_SEARCH

    @pytest.mark.parametrize(
        "context",
        [
            ErrorContext(query="q", status_code=500, error_code="SearchAPIError"),
            ErrorContext(query="q", error_code="TimeoutError", retryable=True),
            None,
        ],
        ids=["500", "timeout", "no_context"],
    )
    def test_a_search_that_ended_on_an_outage_is_not_classified(self, context: ErrorContext | None) -> None:
        err = AllQueriesFailedError("Web search failed", primary_context=context)
        assert classify_terminal_error(err) is None

    def test_browser_launch_error_classified_as_browser_family(self) -> None:
        from myrm_agent_harness.toolkits.browser.exceptions import BrowserLaunchError

        err = BrowserLaunchError("Failed to launch browser: executable not found")
        assert classify_terminal_error(err) == CONFIG_OR_AUTH_BROWSER

    def test_browser_click_target_error_not_classified(self) -> None:
        """Interaction-level failures are page problems, not Myrm config."""
        from myrm_agent_harness.toolkits.browser.exceptions import (
            ClickTargetUnreachableError,
        )

        err = ClickTargetUnreachableError("Click target cannot be brought into the viewport")
        assert classify_terminal_error(err) is None

    def test_browser_navigation_error_not_classified(self) -> None:
        """Page-level failures (403/404/timeout) are site problems, not Myrm config."""
        from myrm_agent_harness.toolkits.browser.exceptions import BrowserNavigationError

        err = BrowserNavigationError(
            "Access forbidden",
            url="https://example.com/protected",
            status_code=403,
            error_text="HTTP 403",
        )
        assert classify_terminal_error(err) is None

    def test_generic_exception_not_classified(self) -> None:
        assert classify_terminal_error(ValueError("boom")) is None

    def test_tool_error_not_classified(self) -> None:
        from myrm_agent_harness.utils.errors import ToolError

        err = ToolError(
            "Command failed",
            diagnostic_info={"error_category": "execution_failure"},
        )
        assert classify_terminal_error(err) is None


# ---------------------------------------------------------------------------
# 2. register_terminal_error files the category of a ToolError or typed exception
# ---------------------------------------------------------------------------


class TestRegisterTerminalError:
    @pytest.mark.parametrize("category", ["network_blocked", "sandbox_ro"])
    def test_tool_error_declaring_a_sandbox_category_registers_it(self, category: str) -> None:
        err = ToolError("blocked", diagnostic_info={"error_category": category})

        assert register_terminal_error(err, "bash_code_execute_tool") == category
        assert get_terminal_errors().get_all() == {category}

    def test_a_category_declared_as_the_enum_member_registers_its_plain_value(self) -> None:
        err = ToolError("blocked", diagnostic_info={"error_category": ToolErrorCategory.SANDBOX_RO})

        assert register_terminal_error(err, "file_write") == "sandbox_ro"
        assert [type(category) for category in get_terminal_errors().get_all()] == [str]

    def test_typed_config_error_registers_its_family(self) -> None:
        err = SearchConfigError("search requires API key configuration", config_key="api_key")

        assert register_terminal_error(err, "web_search_tool") == CONFIG_OR_AUTH_SEARCH
        assert get_terminal_errors().get_all() == {CONFIG_OR_AUTH_SEARCH}

    @pytest.mark.parametrize(
        "error",
        [
            ToolError("failed", diagnostic_info={"error_category": "nonzero_exit"}),
            ToolError("failed", diagnostic_info={"error_category": "guardrail_blocked"}),
            ToolError("failed"),
            SearchAPIError("upstream down", context=ErrorContext(query="q", status_code=500, error_code="E")),
            ValueError("transient"),
        ],
        ids=["nonzero_exit", "guardrail_blocked", "no_category", "search_api_500", "value_error"],
    )
    def test_an_error_a_retry_may_fix_registers_nothing(self, error: Exception) -> None:
        assert register_terminal_error(error, "my_tool") is None
        assert get_terminal_errors().get_all() == set()


class TestRegisterConfigOrAuthError:
    """The replan middleware's registration: a tool's own statement that its configuration is broken."""

    @pytest.mark.parametrize(
        ("error", "family"),
        [
            (SearchConfigError("search requires API key configuration", config_key="api_key"), CONFIG_OR_AUTH_SEARCH),
            (
                SearchAPIError("Invalid API key", context=ErrorContext(query="q", status_code=401, error_code="E")),
                CONFIG_OR_AUTH_SEARCH,
            ),
            (
                AllQueriesFailedError(
                    "Web search failed", primary_context=ErrorContext(query="q", error_code="SearchConfigError")
                ),
                CONFIG_OR_AUTH_SEARCH,
            ),
        ],
        ids=["search_config", "search_api_401", "search_aggregate_missing_key"],
    )
    def test_a_typed_failure_registers_its_family(self, error: Exception, family: str) -> None:
        assert register_config_or_auth_error(error, "web_search_tool") == family
        assert get_terminal_errors().get_all() == {family}

    @pytest.mark.parametrize("category", ["network_blocked", "sandbox_ro"])
    def test_a_sandbox_category_declared_from_command_output_registers_nothing(self, category: str) -> None:
        err = ToolError("blocked", diagnostic_info={"error_category": category})

        assert register_config_or_auth_error(err, "bash_code_execute_tool") is None
        assert get_terminal_errors().get_all() == set()


# ---------------------------------------------------------------------------
# 3. handle_execution_error registers terminal errors
# ---------------------------------------------------------------------------


class TestHandleExecutionErrorRegistersTerminalError:
    @pytest.mark.asyncio
    async def test_config_error_registers_family_tag(self) -> None:
        from myrm_agent_harness.agent.middlewares.tooling._tool_execution_lifecycle import (
            handle_execution_error,
        )

        err = SearchConfigError("search requires API key configuration", config_key="api_key")
        with (
            patch("myrm_agent_harness.agent.hooks.executor.fire_hook", new_callable=AsyncMock),
            patch("myrm_agent_harness.agent.middlewares.tooling._mutation_verifier.record_mutation_result"),
        ):
            result = await handle_execution_error(err, "web_search_tool", "call_1", {"questions": ["x"]})

        assert CONFIG_OR_AUTH_SEARCH in get_terminal_errors().get_all()
        assert isinstance(result, ToolMessage)
        assert result.status == "error"

    @pytest.mark.asyncio
    async def test_retryable_error_does_not_register(self) -> None:
        from myrm_agent_harness.agent.middlewares.tooling._tool_execution_lifecycle import (
            handle_execution_error,
        )

        err = ValueError("transient")
        with (
            patch("myrm_agent_harness.agent.hooks.executor.fire_hook", new_callable=AsyncMock),
            patch("myrm_agent_harness.agent.middlewares.tooling._mutation_verifier.record_mutation_result"),
        ):
            result = await handle_execution_error(err, "web_search_tool", "call_2", {"questions": ["x"]})

        assert get_terminal_errors().get_all() == set()
        assert isinstance(result, ToolMessage)


# ---------------------------------------------------------------------------
# 4. check_circuit_breaker blocks only same-family tools
# ---------------------------------------------------------------------------


class TestCircuitBreakerConfigOrAuth:
    def test_search_family_blocks_search_tool(self) -> None:
        from myrm_agent_harness.agent.middlewares.tooling._circuit_breaker import check_circuit_breaker

        registry = MagicMock()
        registry._load = MagicMock()
        registry.get_all.return_value = {CONFIG_OR_AUTH_SEARCH}
        with patch(
            "myrm_agent_harness.agent.middlewares.tooling._circuit_breaker.get_terminal_errors",
            return_value=registry,
        ):
            result = check_circuit_breaker("web_search_tool", "call_3")
        assert result is not None
        assert isinstance(result.content, str)
        assert "circuit breaker" in result.content.lower()
        assert "Search is unavailable" in result.content
        assert "config_or_auth" not in result.content

    def test_search_family_does_not_block_browser_tool(self) -> None:
        """A broken search config must not disable browser tools (independent infra)."""
        from myrm_agent_harness.agent.middlewares.tooling._circuit_breaker import check_circuit_breaker

        registry = MagicMock()
        registry._load = MagicMock()
        registry.get_all.return_value = {CONFIG_OR_AUTH_SEARCH}
        with patch(
            "myrm_agent_harness.agent.middlewares.tooling._circuit_breaker.get_terminal_errors",
            return_value=registry,
        ):
            result = check_circuit_breaker("browser_navigate", "call_4")
        assert result is None

    def test_browser_family_blocks_browser_tool(self) -> None:
        from myrm_agent_harness.agent.middlewares.tooling._circuit_breaker import check_circuit_breaker

        registry = MagicMock()
        registry._load = MagicMock()
        registry.get_all.return_value = {CONFIG_OR_AUTH_BROWSER}
        with patch(
            "myrm_agent_harness.agent.middlewares.tooling._circuit_breaker.get_terminal_errors",
            return_value=registry,
        ):
            result = check_circuit_breaker("browser_navigate", "call_5")
        assert result is not None

    def test_browser_family_does_not_block_search_tool(self) -> None:
        """A broken browser environment must not disable search tools."""
        from myrm_agent_harness.agent.middlewares.tooling._circuit_breaker import check_circuit_breaker

        registry = MagicMock()
        registry._load = MagicMock()
        registry.get_all.return_value = {CONFIG_OR_AUTH_BROWSER}
        with patch(
            "myrm_agent_harness.agent.middlewares.tooling._circuit_breaker.get_terminal_errors",
            return_value=registry,
        ):
            result = check_circuit_breaker("web_search_tool", "call_6")
        assert result is None

    def test_allows_non_network_tool(self) -> None:
        from myrm_agent_harness.agent.middlewares.tooling._circuit_breaker import check_circuit_breaker

        registry = MagicMock()
        registry._load = MagicMock()
        registry.get_all.return_value = {CONFIG_OR_AUTH_SEARCH}
        with patch(
            "myrm_agent_harness.agent.middlewares.tooling._circuit_breaker.get_terminal_errors",
            return_value=registry,
        ):
            result = check_circuit_breaker("file_write", "call_7")
        assert result is None

    def test_allows_when_not_registered(self) -> None:
        from myrm_agent_harness.agent.middlewares.tooling._circuit_breaker import check_circuit_breaker

        registry = MagicMock()
        registry._load = MagicMock()
        registry.get_all.return_value = {}
        with patch(
            "myrm_agent_harness.agent.middlewares.tooling._circuit_breaker.get_terminal_errors",
            return_value=registry,
        ):
            result = check_circuit_breaker("web_search_tool", "call_8")
        assert result is None


class TestCircuitBreakerToolNames:
    """A tool is refused when a whole word of its name says it depends on the failed resource."""

    @pytest.mark.parametrize("category", [CONFIG_OR_AUTH_SEARCH, "network_blocked"])
    def test_memory_search_is_not_a_web_tool(self, category: str) -> None:
        from myrm_agent_harness.agent.middlewares.tooling._circuit_breaker import check_circuit_breaker

        get_terminal_errors().add(category)

        assert check_circuit_breaker("memory_search_tool", "call_1") is None

    @pytest.mark.parametrize("tool", ["web_search_tool", "web_search", "search_web"])
    def test_web_search_is_the_search_family(self, tool: str) -> None:
        from myrm_agent_harness.agent.middlewares.tooling._circuit_breaker import check_circuit_breaker

        get_terminal_errors().add(CONFIG_OR_AUTH_SEARCH)

        result = check_circuit_breaker(tool, "call_1")

        assert result is not None
        assert "Circuit breaker active for search tools" in result.content

    @pytest.mark.parametrize(
        "tool", ["web_search_tool", "web_fetch_tool", "browser_navigate_tool", "mcp_filesystem_read"]
    )
    def test_a_network_block_refuses_every_tool_that_reaches_out(self, tool: str) -> None:
        from myrm_agent_harness.agent.middlewares.tooling._circuit_breaker import check_circuit_breaker

        get_terminal_errors().add("network_blocked")

        assert check_circuit_breaker(tool, "call_1") is not None

    @pytest.mark.parametrize("tool", ["file_write", "file_edit_tool", "dir_create", "append_note"])
    def test_a_read_only_sandbox_refuses_every_tool_that_writes(self, tool: str) -> None:
        from myrm_agent_harness.agent.middlewares.tooling._circuit_breaker import check_circuit_breaker

        get_terminal_errors().add("sandbox_ro")

        assert check_circuit_breaker(tool, "call_1") is not None

    @pytest.mark.parametrize("tool", ["perform_task", "terminal_status", "platform_info"])
    def test_a_keyword_inside_a_longer_word_does_not_count(self, tool: str) -> None:
        from myrm_agent_harness.agent.middlewares.tooling._circuit_breaker import check_circuit_breaker

        get_terminal_errors().add("sandbox_ro")

        assert check_circuit_breaker(tool, "call_1") is None
