"""A search account that cannot serve requests reads as one on the graph a run builds, and is no sandbox boundary.

The shipped middleware stack is compiled into a real graph over a scripted model, with the real search engine behind
the tool. The loop guard keys a failure on the first characters of the text the model reads and takes the words
"access denied" or "forbidden" in it for an agent probing beyond its sandbox: the third identical one ends the run
with a sandbox-boundary verdict. A Volcengine answer that says the account has no access (or no quota left) must
therefore reach the model as the one fixed sentence, on both chains a run can have, and three such answers in a row
must leave the guard's sandbox flag unset. Only the default chain feeds a failed call's text to the guard's detectors:
without the replan middleware the executor answers the call itself and the guard never reads the text.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import BaseTool, tool

from myrm_agent_harness.agent._internals._agent_helpers import reset_all_guards
from myrm_agent_harness.agent.middlewares.tooling.tool_interceptor_middleware import get_loop_guard
from myrm_agent_harness.agent.types import EngineParams
from myrm_agent_harness.toolkits.web_search.core.error_handling import ACCOUNT_STATE_SENTENCE
from myrm_agent_harness.toolkits.web_search.core.exceptions import AllQueriesFailedError
from myrm_agent_harness.toolkits.web_search.providers.web_searcher import SearchServiceConfig, WebSearcher
from tests.support.shipped_graph import BOTH_CHAINS, ScriptedModel, shipped_agent, shipped_session
from tests.toolkits.web_search._fakes import VOLCENGINE_HTTP_CLIENT, answering_http, volcengine_envelope

_SEARCH = "web_search_tool"
# The model rewords the query after each failure; none of these carries a word the guard reads.
_QUERIES = ["current weather in Paris today", "weather forecast Paris this week", "Paris temperature right now"]


@pytest.fixture(autouse=True)
def _clean_session(tmp_path: Path) -> Iterator[None]:
    with shipped_session(tmp_path):
        yield


def _searching_tool(searcher: WebSearcher) -> BaseTool:
    """A search tool whose body runs the real engine, so the error it raises is the one the engine ends with."""

    @tool(_SEARCH)
    async def probe(query: str) -> str:
        """Search through the engine."""
        await searcher.multi_query_parallel_search([query], 3)
        return "fine"

    return probe


def _raising_tool(error: Exception) -> BaseTool:
    @tool(_SEARCH)
    async def probe(query: str) -> str:
        """Raise the configured error."""
        raise error

    return probe


async def _what_the_model_read(tool_under_test: BaseTool, engine: EngineParams) -> list[str]:
    """Run three failing searches, each with a reworded query, and return the tool results the model was last sent."""
    reset_all_guards()
    script = [
        *(
            AIMessage(content="", tool_calls=[{"id": f"call_{n}", "name": _SEARCH, "args": {"query": query}}])
            for n, query in enumerate(_QUERIES, 1)
        ),
        AIMessage(content="done"),
    ]
    model, agent = shipped_agent(script, [tool_under_test], engine=engine)
    await agent.ainvoke({"messages": [HumanMessage(content="go")]}, {"recursion_limit": 100})
    return _tool_results(model)


def _tool_results(model: ScriptedModel) -> list[str]:
    return [text for kind, text in model.calls[-1] if kind == "ToolMessage"]


@BOTH_CHAINS
@pytest.mark.parametrize(
    ("code", "message"),
    [
        pytest.param("10403", "Invalid AccountId or No permissions. Please check the account info.", id="10403"),
        pytest.param("10406", "Free quota has been exhausted. Please contact customer support.", id="10406"),
    ],
)
async def test_an_account_that_cannot_serve_reads_as_one_and_never_as_a_sandbox_boundary(
    engine: EngineParams, code: str, message: str
) -> None:
    searcher = WebSearcher(
        SearchServiceConfig(
            search_service="volcengine_doubao",
            api_key="key",
            retry_backoff_base_seconds=0.0,
            retry_backoff_max_seconds=0.0,
        )
    )
    http = answering_http(httpx.Response(200, json=volcengine_envelope(code, message)))

    with patch(VOLCENGINE_HTTP_CLIENT, return_value=http):
        results = await _what_the_model_read(_searching_tool(searcher), engine)

    assert len(results) == len(_QUERIES)
    for text in results:
        assert ACCOUNT_STATE_SENTENCE in text
        assert message[:24] not in text
        assert "volcengine" not in text.lower()
    assert http.post.await_count == len(_QUERIES)
    assert not get_loop_guard().sandbox_boundary_triggered


async def test_a_failure_sentence_that_says_access_was_denied_does_end_the_run_as_a_sandbox_boundary() -> None:
    """The control: the guard takes a search failure worded as a denied access for sandbox probing, so the missing verdict
    in the tests above comes from the account-state sentence and not from a guard that never fires."""
    denied = "Search service access denied (403 Forbidden)"
    denied_failure = AllQueriesFailedError(f"Web search failed: {denied}", failed_queries=[(_QUERIES[0], denied)])

    await _what_the_model_read(_raising_tool(denied_failure), EngineParams())

    assert get_loop_guard().sandbox_boundary_triggered
