"""A tool exception registers its terminal category before the next call, on the graph a run builds.

The shipped middleware stack is compiled into a real graph over a scripted model. In that stack the replan middleware
answers a failed tool call inside the interceptor, so the executor and the interceptor's error handler never see the
exception. A typed configuration, credential or launch failure must trip the circuit breaker with and without that
middleware; a sandbox category read from command output trips it only without, because on the default chain a
refused local connection or a read-only ``.git`` would otherwise disable the web, browser or write tools for the rest
of the run.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import BaseTool, tool

from myrm_agent_harness.agent._internals._agent_helpers import reset_all_guards
from myrm_agent_harness.agent.middlewares._session_context import get_terminal_errors
from myrm_agent_harness.agent.types import EngineParams
from myrm_agent_harness.toolkits.browser.exceptions import BrowserLaunchError, BrowserNavigationError
from myrm_agent_harness.toolkits.web_search.core.exceptions import ErrorContext, SearchAPIError, SearchConfigError
from myrm_agent_harness.toolkits.web_search.providers.web_searcher import WebSearcher
from myrm_agent_harness.utils.errors import ToolError
from tests.support.shipped_graph import shipped_agent, shipped_session
from tests.toolkits.web_search._fakes import SEARCH_SHAPES, shaped_searcher

SEARCH = "web_search_tool"
FETCH = "web_fetch_tool"
BROWSER = "browser_navigate_tool"
MEMORY = "memory_search_tool"
WRITE = "file_write"
BASH = "bash_code_execute_tool"

BOTH_CHAINS = pytest.mark.parametrize(
    "engine",
    [EngineParams(), EngineParams(enable_replan=False)],
    ids=["with_replan", "without_replan"],
)


@dataclass
class Ran:
    """The tools whose body ran, in order: a call the circuit breaker refuses never gets there."""

    names: list[str] = field(default_factory=list)


def _tool(ran: Ran, name: str, error: Exception | None = None) -> BaseTool:
    @tool(name)
    async def probe(query: str) -> str:
        """Raise the configured error, or answer."""
        ran.names.append(name)
        if error is not None:
            raise error
        return "fine"

    return probe


def _searching_tool(ran: Ran, searcher: WebSearcher) -> BaseTool:
    """A search tool whose body runs the real engine, so the error it raises is the one the engine ends with."""

    @tool(SEARCH)
    async def probe(query: str) -> str:
        """Search through the engine."""
        ran.names.append(SEARCH)
        await searcher.multi_query_parallel_search([query], 3)
        return "fine"

    return probe


def _call(number: int, tool_name: str) -> AIMessage:
    return AIMessage(
        content="", tool_calls=[{"id": f"call_{number}", "name": tool_name, "args": {"query": f"q{number}"}}]
    )


async def _run(script: list[AIMessage], tools: list[BaseTool], engine: EngineParams) -> dict[str, ToolMessage]:
    """One run as ``run_agent_loop`` starts it: its per-run state is reset before the graph streams.

    Returns the tool messages by call id.
    """
    reset_all_guards()
    _, agent = shipped_agent(script, tools, engine=engine)
    result = await agent.ainvoke({"messages": [HumanMessage(content="go")]}, {"recursion_limit": 100})
    return {m.tool_call_id: m for m in result["messages"] if isinstance(m, ToolMessage)}


@pytest.fixture(autouse=True)
def _clean_session(tmp_path: Path):
    with shipped_session(tmp_path):
        yield


@BOTH_CHAINS
async def test_a_search_config_error_circuit_breaks_the_next_search_call(engine: EngineParams) -> None:
    ran = Ran()
    error = SearchConfigError("search requires API key configuration", config_key="api_key")
    script = [_call(1, SEARCH), _call(2, SEARCH), AIMessage(content="done")]

    messages = await _run(script, [_tool(ran, SEARCH, error)], engine)

    assert ran.names == [SEARCH]
    assert get_terminal_errors().get_all() == {"config_or_auth:search"}
    assert "Circuit breaker active for search tools" in str(messages["call_2"].content)


@BOTH_CHAINS
@SEARCH_SHAPES
async def test_a_search_without_a_key_circuit_breaks_the_next_search_call_in_every_shape(
    engine: EngineParams, hops: int, chained: bool
) -> None:
    """The error is the one the real engine ends with, whether one provider, a chain of one or a chain of two failed."""
    ran = Ran()
    searcher = shaped_searcher(hops, chained=chained, key=None)
    script = [_call(1, SEARCH), _call(2, SEARCH), AIMessage(content="done")]

    messages = await _run(script, [_searching_tool(ran, searcher)], engine)

    assert ran.names == [SEARCH]
    assert get_terminal_errors().get_all() == {"config_or_auth:search"}
    assert "Circuit breaker active for search tools" in str(messages["call_2"].content)


@BOTH_CHAINS
async def test_a_search_config_error_leaves_every_other_tool_alone(engine: EngineParams) -> None:
    ran = Ran()
    error = SearchConfigError("search requires API key configuration", config_key="api_key")
    script = [_call(1, SEARCH), _call(2, BROWSER), _call(3, FETCH), _call(4, MEMORY), AIMessage(content="done")]
    tools = [_tool(ran, SEARCH, error), _tool(ran, BROWSER), _tool(ran, FETCH), _tool(ran, MEMORY)]

    await _run(script, tools, engine)

    assert ran.names == [SEARCH, BROWSER, FETCH, MEMORY]
    assert get_terminal_errors().get_all() == {"config_or_auth:search"}


@BOTH_CHAINS
async def test_a_browser_launch_failure_circuit_breaks_the_next_browser_call_only(engine: EngineParams) -> None:
    ran = Ran()
    error = BrowserLaunchError("Failed to launch browser: executable not found")
    script = [_call(1, BROWSER), _call(2, BROWSER), _call(3, SEARCH), AIMessage(content="done")]

    messages = await _run(script, [_tool(ran, BROWSER, error), _tool(ran, SEARCH)], engine)

    assert ran.names == [BROWSER, SEARCH]
    assert get_terminal_errors().get_all() == {"config_or_auth:browser"}
    assert "Circuit breaker active for browser tools" in str(messages["call_2"].content)


@pytest.mark.parametrize(
    ("category", "follow_up"),
    [("network_blocked", FETCH), ("sandbox_ro", WRITE)],
    ids=["network_blocked", "sandbox_ro"],
)
async def test_the_default_chain_does_not_file_a_sandbox_category_read_from_command_output(
    category: str, follow_up: str
) -> None:
    """A refused local connection reads as ``network_blocked``, a git lock in a read-only checkout as ``sandbox_ro``."""
    ran = Ran()
    error = ToolError("command failed", diagnostic_info={"error_category": category})
    script = [_call(1, BASH), _call(2, follow_up), AIMessage(content="done")]

    await _run(script, [_tool(ran, BASH, error), _tool(ran, follow_up)], EngineParams())

    assert ran.names == [BASH, follow_up]
    assert get_terminal_errors().get_all() == set()


@pytest.mark.parametrize(
    ("category", "refused"), [("network_blocked", FETCH), ("sandbox_ro", WRITE)], ids=["network_blocked", "sandbox_ro"]
)
async def test_without_the_replan_middleware_a_declared_sandbox_category_refuses_its_tools(
    category: str, refused: str
) -> None:
    ran = Ran()
    error = ToolError("command failed", diagnostic_info={"error_category": category})
    script = [_call(1, BASH), _call(2, refused), _call(3, MEMORY), AIMessage(content="done")]
    tools = [_tool(ran, BASH, error), _tool(ran, refused), _tool(ran, MEMORY)]

    messages = await _run(script, tools, EngineParams(enable_replan=False))

    assert ran.names == [BASH, MEMORY]
    assert get_terminal_errors().get_all() == {category}
    assert f"Circuit breaker active for {category}" in str(messages["call_2"].content)


@BOTH_CHAINS
@pytest.mark.parametrize(
    "error",
    [
        ToolError("exit 1", diagnostic_info={"error_category": "nonzero_exit"}),
        SearchAPIError("upstream down", context=ErrorContext(query="q", status_code=500, error_code="E")),
        BrowserNavigationError("HTTP 403", url="https://example.com", status_code=403, error_text="forbidden"),
    ],
    ids=["nonzero_exit", "search_api_500", "browser_navigation"],
)
async def test_an_error_a_retry_may_fix_leaves_the_breaker_closed(engine: EngineParams, error: Exception) -> None:
    ran = Ran()
    script = [_call(1, SEARCH), _call(2, SEARCH), AIMessage(content="done")]

    await _run(script, [_tool(ran, SEARCH, error)], engine)

    assert ran.names == [SEARCH, SEARCH]
    assert get_terminal_errors().get_all() == set()


async def test_a_plain_exception_leaves_the_breaker_closed() -> None:
    """Default chain only: without the replan middleware the executor retries a plain exception and raises it."""
    ran = Ran()
    script = [_call(1, SEARCH), _call(2, SEARCH), AIMessage(content="done")]

    await _run(script, [_tool(ran, SEARCH, ValueError("transient"))], EngineParams())

    assert ran.names == [SEARCH, SEARCH]
    assert get_terminal_errors().get_all() == set()
