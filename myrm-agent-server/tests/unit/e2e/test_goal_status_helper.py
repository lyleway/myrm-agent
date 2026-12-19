"""The goal Chrome E2E drives goal status through the controls the goal API accepts: each names its goal."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from cdp_chat.support import goal as goal_support

_API = "http://127.0.0.1:1"


@pytest.mark.parametrize(
    ("status", "control"),
    [("wait", "unwait"), ("paused", "resume"), ("budget_limited", "resume"), ("needs_human_review", "reject")],
)
def test_a_goal_goes_back_to_work_through_the_control_its_status_allows(status: str, control: str) -> None:
    goal = {"goal_id": "goal-1", "status": status}

    with (
        patch.object(goal_support, "fetch_e2e_goal_status", return_value=goal),
        patch.object(goal_support, "post_goal_status_action", return_value={"new_status": "active"}) as post,
    ):
        outcome = goal_support.ensure_e2e_goal_active("chat-1", api_url=_API)

    assert outcome == {"ok": True, "status": "active"}
    post.assert_called_once_with("chat-1", "goal-1", control, api_url=_API)


def test_an_active_goal_needs_no_control() -> None:
    with (
        patch.object(goal_support, "fetch_e2e_goal_status", return_value={"goal_id": "goal-1", "status": "active"}),
        patch.object(goal_support, "post_goal_status_action") as post,
    ):
        assert goal_support.ensure_e2e_goal_active("chat-1", api_url=_API) == {"ok": True, "status": "active"}

    post.assert_not_called()


@pytest.mark.parametrize(
    ("status", "error"), [("complete", "terminal-complete"), ("pending_approval", "unexpected-status-pending_approval")]
)
def test_a_goal_no_control_can_put_back_to_work_is_reported_not_forced(status: str, error: str) -> None:
    with (
        patch.object(goal_support, "fetch_e2e_goal_status", return_value={"goal_id": "goal-1", "status": status}),
        patch.object(goal_support, "post_goal_status_action") as post,
    ):
        outcome = goal_support.ensure_e2e_goal_active("chat-1", api_url=_API)

    assert outcome["ok"] is False
    assert outcome["err"] == error
    post.assert_not_called()


def test_a_refused_control_is_reported_with_the_servers_answer() -> None:
    refusal = {"ok": False, "error": "HTTP Error 409: Conflict"}

    with (
        patch.object(goal_support, "fetch_e2e_goal_status", return_value={"goal_id": "goal-1", "status": "paused"}),
        patch.object(goal_support, "post_goal_status_action", return_value=refusal),
    ):
        outcome = goal_support.ensure_e2e_goal_active("chat-1", api_url=_API)

    assert outcome == {"ok": False, "err": "resume-failed", "payload": refusal, "prior_status": "paused"}


def test_the_status_post_names_the_goal_and_carries_the_optional_fields() -> None:
    with patch.object(goal_support, "_e2e_api_post_json", return_value={"new_status": "wait"}) as post:
        payload = goal_support.post_goal_status_action(
            "chat-1", "goal-1", "wait", api_url=f"{_API}/", note="note", wait_reason="CI running"
        )

    assert payload == {"new_status": "wait"}
    post.assert_called_once_with(
        f"{_API}/api/v1/goals/chat-1/status",
        {"action": "wait", "goal_id": "goal-1", "note": "note", "wait_reason": "CI running"},
        timeout_sec=15.0,
    )
