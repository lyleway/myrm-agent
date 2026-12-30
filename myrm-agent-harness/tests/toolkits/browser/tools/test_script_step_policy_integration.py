"""A browser script's refused step never reaches a real page; a step the policy allows runs on it, and a script
with no policy refuses every step.

The policy is the permission engine's own verdict under a read-only profile, given for each step as its standalone
tool would judge the same call, so these tests take the path the agent takes without a model.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from langchain_core.tools import BaseTool

from myrm_agent_harness.agent.security.engine import evaluate_tool_call
from myrm_agent_harness.agent.security.types import PermissionAction, SecurityConfig
from myrm_agent_harness.core.security.tool_registry import resolve_permission_type
from myrm_agent_harness.toolkits.browser import BrowserSession
from myrm_agent_harness.toolkits.browser.pool import ContextType, GlobalBrowserPool
from myrm_agent_harness.toolkits.browser.tools import ScriptStepPolicy, create_browser_tools

pytestmark = pytest.mark.integration

_PAGE = """
<!DOCTYPE html>
<html>
<body>
    <input id="query" aria-label="Query">
    <button id="go" onclick="document.title = 'clicked'">Go</button>
</body>
</html>
"""


def _read_only_policy() -> ScriptStepPolicy:
    security = SecurityConfig.readonly()

    def judge(tool_name: str, tool_input: dict[str, object]) -> PermissionAction:
        action, _ = evaluate_tool_call(
            resolve_permission_type(tool_name, tool_input), tool_input, security, tool_name=tool_name
        )
        return action

    return judge


@pytest.fixture(scope="module")
async def browser_pool() -> AsyncIterator[GlobalBrowserPool]:
    pool = GlobalBrowserPool(max_browsers=1)
    await pool.warmup(browsers=1, pages_per_context=1)
    yield pool
    await pool.shutdown()


@pytest.fixture
async def session(browser_pool: GlobalBrowserPool) -> AsyncIterator[BrowserSession]:
    browser_session = BrowserSession(browser_pool, ContextType.AGENT)
    yield browser_session
    await browser_session.close()


async def _open_page(session: BrowserSession) -> dict[str, str]:
    """Load the page, take a snapshot and return the ref of each role the page offers."""
    await session.new_tab("about:blank")
    await session.get_active_page().set_content(_PAGE)
    await session.snapshot()
    return {info.role: ref for ref, info in session.get_all_refs().items()}


def _script_tool(session: BrowserSession, policy: ScriptStepPolicy | None = None) -> BaseTool:
    """The script tool with *policy*; without one, the factory's own default applies."""
    tools = create_browser_tools(session) if policy is None else create_browser_tools(session, step_policy=policy)
    return {tool.name: tool for tool in tools}["browser_execute_script_tool"]


async def test_a_refused_fill_never_reaches_the_page(session: BrowserSession) -> None:
    refs = await _open_page(session)
    tool = _script_tool(session, _read_only_policy())

    result = await tool.ainvoke({"script": f"await session.interact('fill', '{refs['textbox']}', 'typed-by-script')"})

    assert "step 1 (fill) is not permitted under the current permissions" in result
    assert await session.evaluate("document.getElementById('query').value") == ""


async def test_a_refused_javascript_evaluation_is_not_run(session: BrowserSession) -> None:
    await _open_page(session)
    tool = _script_tool(session, _read_only_policy())

    result = await tool.ainvoke({"script": "print(await session.evaluate('document.title = \"changed\"'))"})

    assert "step 1 (evaluate) is not permitted under the current permissions" in result
    assert await session.evaluate("document.title") == ""


async def test_a_click_the_policy_allows_runs_on_the_page(session: BrowserSession) -> None:
    refs = await _open_page(session)
    tool = _script_tool(session, _read_only_policy())

    result = await tool.ainvoke({"script": f"await session.interact('click', '{refs['button']}')"})

    assert "is not permitted" not in result
    assert await session.evaluate("document.title") == "clicked"


async def test_without_a_policy_every_step_is_refused(session: BrowserSession) -> None:
    refs = await _open_page(session)
    tool = _script_tool(session)

    result = await tool.ainvoke({"script": f"await session.interact('fill', '{refs['textbox']}', 'typed-by-script')"})

    assert "step 1 (fill) is not permitted under the current permissions" in result
    assert await session.evaluate("document.getElementById('query').value") == ""
