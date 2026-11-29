"""Unit tests for approvals inside a browser_interact batch: only the first step may ask a person.

Resuming an approval runs the interrupted tool call again from its first line, so a batch that asked in its middle
would run the steps before that one twice. Mock LangGraph interrupt only; the real browser contract is in
`tests/toolkits/browser/test_batch_approval_resume_integration.py`.
"""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.tools import BaseTool

from myrm_agent_harness.toolkits.browser.snapshot.aria_types import RefInfo
from myrm_agent_harness.toolkits.browser.tools.interact import InteractStep, create_interact_tool
from myrm_agent_harness.toolkits.browser.tools.semantic_dom_hitl import (
    BatchApprovalRequiredError,
    enforce_semantic_interaction_guard,
    following_earlier_steps,
)

_REFS = {
    "e1": RefInfo(role="button", name="Delete Repository"),
    "e2": RefInfo(role="button", name="Search"),
    "e3": RefInfo(role="button", name="Delete Account"),
}


@pytest.fixture
def mock_session() -> MagicMock:
    session = MagicMock()
    page = MagicMock()
    page.url = "https://example.com/app"
    session.get_active_page.return_value = page
    session.download_enabled = False

    async def guarded_interact(action: str, ref: str, text: str = "", verify_goal: str | None = None) -> str:
        """The part of BrowserSession.interact that matters here: the approval gate in front of the click."""
        blocked = await enforce_semantic_interaction_guard(
            session=session,
            tool_name="browser_interact_tool",
            action=action,
            ref=ref,
            ref_info=_REFS[ref],
            text=text,
        )
        return blocked or f"Clicked {ref}"

    session.interact = AsyncMock(side_effect=guarded_interact)
    return session


@pytest.fixture
def interact_tool(mock_session: MagicMock) -> Iterator[BaseTool]:
    with patch("myrm_agent_harness.core.security.credential_vault.get_global_credential_vault") as vault:
        vault.return_value.list_labels.return_value = []
        yield create_interact_tool(mock_session)


class TestTheGate:
    """`following_earlier_steps` turns a question to a person into a refusal, for every high-risk step."""

    @pytest.mark.asyncio
    async def test_a_high_risk_click_that_follows_others_is_refused_without_asking(
        self, mock_session: MagicMock
    ) -> None:
        with (
            patch("langgraph.types.interrupt") as interrupt,
            following_earlier_steps(),
            pytest.raises(BatchApprovalRequiredError, match="Delete Repository") as refused,
        ):
            await enforce_semantic_interaction_guard(
                session=mock_session,
                tool_name="browser_interact_tool",
                action="click",
                ref="e1",
                ref_info=_REFS["e1"],
            )
        interrupt.assert_not_called()
        assert "own browser_interact_tool call (without steps)" in str(refused.value), "the model learns where to ask"

    @pytest.mark.asyncio
    async def test_a_safe_click_that_follows_others_still_runs(self, mock_session: MagicMock) -> None:
        with patch("langgraph.types.interrupt") as interrupt, following_earlier_steps():
            blocked = await enforce_semantic_interaction_guard(
                session=mock_session,
                tool_name="browser_interact_tool",
                action="click",
                ref="e2",
                ref_info=_REFS["e2"],
            )
        assert blocked is None
        interrupt.assert_not_called()

    @pytest.mark.asyncio
    async def test_the_refusal_is_audited_as_a_denial(self, mock_session: MagicMock) -> None:
        with (
            patch("langgraph.types.interrupt"),
            patch("myrm_agent_harness.core.security.audit.record_decision") as record,
            following_earlier_steps(),
            pytest.raises(BatchApprovalRequiredError),
        ):
            await enforce_semantic_interaction_guard(
                session=mock_session,
                tool_name="browser_interact_tool",
                action="click",
                ref="e1",
                ref_info=_REFS["e1"],
            )
        record.assert_called_once()
        tool_name, decision, reason = record.call_args.args
        assert (tool_name, decision) == ("browser_interact_tool", "DENY")
        assert "Delete Repository" in reason

    @pytest.mark.asyncio
    async def test_the_same_click_asks_again_once_the_batch_is_left(self, mock_session: MagicMock) -> None:
        with patch("langgraph.types.interrupt", return_value={"decision": "approve"}) as interrupt:
            with following_earlier_steps():
                pass
            blocked = await enforce_semantic_interaction_guard(
                session=mock_session,
                tool_name="browser_interact_tool",
                action="click",
                ref="e1",
                ref_info=_REFS["e1"],
            )
        assert blocked is None
        interrupt.assert_called_once()


class TestTheBatch:
    @pytest.mark.asyncio
    async def test_the_first_step_asks_and_the_steps_after_it_follow(self, interact_tool: BaseTool) -> None:
        steps = [InteractStep(action="click", ref="e1"), InteractStep(action="click", ref="e2")]
        with patch("langgraph.types.interrupt", return_value={"decision": "approve"}) as interrupt:
            result = await interact_tool.ainvoke({"steps": steps})
        interrupt.assert_called_once()
        assert "Step 1 (click e1): Clicked e1" in result
        assert "Step 2 (click e2): Clicked e2" in result
        assert "[APPROVAL_NEEDED]" not in result

    @pytest.mark.asyncio
    async def test_a_later_step_that_needs_a_person_ends_the_batch_without_asking(
        self, mock_session: MagicMock, interact_tool: BaseTool
    ) -> None:
        steps = [
            InteractStep(action="click", ref="e2"),
            InteractStep(action="click", ref="e1"),
            InteractStep(action="click", ref="e2"),
        ]
        with patch("langgraph.types.interrupt") as interrupt:
            result = await interact_tool.ainvoke({"steps": steps})
        interrupt.assert_not_called()
        assert "Step 1 (click e2): Clicked e2" in result
        assert "Step 2 (click e1): [APPROVAL_NEEDED]" in result
        assert 'Destructive action: [button] "Delete Repository"' in result
        assert "[BATCH_HALTED: Remaining 1 steps were not run.]" in result
        assert "Step 3" not in result
        assert mock_session.interact.await_count == 2

    @pytest.mark.asyncio
    async def test_a_refused_last_step_has_nothing_after_it_to_halt(self, interact_tool: BaseTool) -> None:
        steps = [InteractStep(action="click", ref="e2"), InteractStep(action="click", ref="e3")]
        with patch("langgraph.types.interrupt") as interrupt:
            result = await interact_tool.ainvoke({"steps": steps})
        interrupt.assert_not_called()
        assert "Step 2 (click e3): [APPROVAL_NEEDED]" in result
        assert "[BATCH_HALTED" not in result

    @pytest.mark.asyncio
    async def test_a_single_click_asks_after_a_batch_was_refused(self, interact_tool: BaseTool) -> None:
        steps = [InteractStep(action="click", ref="e2"), InteractStep(action="click", ref="e1")]
        with patch("langgraph.types.interrupt", return_value={"decision": "approve"}) as interrupt:
            await interact_tool.ainvoke({"steps": steps})
            interrupt.assert_not_called()
            result = await interact_tool.ainvoke({"action": "click", "ref": "e1"})
        interrupt.assert_called_once()
        assert "Clicked e1" in result
