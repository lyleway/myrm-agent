"""A tool result the privacy policy rewrites still carries what the stream reads from it.

The failure category and the run limit travel in ``additional_kwargs``. A rewrite that rebuilt the message without
them would turn the result that stops a tool into an ordinary failure on its way to the person watching the run.
The policy and the classifier are the real ones; only the trackers the rewrite reports to are replaced.
"""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import patch

import pytest
from langchain_core.messages import ToolMessage

from myrm_agent_harness.agent.middlewares.replan_middleware import ENGINE_LIMIT_KWARG, REPLAN_LIMIT_TYPE
from myrm_agent_harness.agent.middlewares.tooling._tool_helpers.helpers import check_tool_result_pii
from myrm_agent_harness.core.security.guards.privacy_tracker import set_privacy_policy
from myrm_agent_harness.core.security.types.privacy import PIIAction, PrivacyPolicy

_PHONE = "13800138000"
_KWARGS = {"error_category": "guardrail_blocked", ENGINE_LIMIT_KWARG: REPLAN_LIMIT_TYPE}


@pytest.fixture(autouse=True)
def _isolated_privacy_state() -> Iterator[None]:
    with (
        patch("myrm_agent_harness.agent.middlewares.tooling._tool_helpers.helpers.record_decision"),
        patch("myrm_agent_harness.agent.security.guards.privacy_tracker.get_privacy_tracker"),
        patch("myrm_agent_harness.agent.security.guards.taint_tracker.get_taint_tracker"),
    ):
        yield
    set_privacy_policy(None)


@pytest.mark.parametrize("action", [PIIAction.REDACT, PIIAction.BLOCK])
def test_a_redacted_result_keeps_its_additional_kwargs(action: PIIAction) -> None:
    set_privacy_policy(PrivacyPolicy(enabled=True, s2_action=action, s3_action=action))
    msg = ToolMessage(
        content=f"ToolExecutionError: call {_PHONE} failed",
        name="t",
        tool_call_id="call_1",
        status="error",
        additional_kwargs=dict(_KWARGS),
    )

    rewritten, text = check_tool_result_pii(msg, str(msg.content), "t")

    assert _PHONE not in text
    assert _PHONE not in str(rewritten.content)
    assert rewritten.additional_kwargs == _KWARGS
    assert rewritten.status == "error"
