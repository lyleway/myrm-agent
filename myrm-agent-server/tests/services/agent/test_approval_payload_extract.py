"""Tests for the interrupt payload helpers: registry payload extraction and the checks of what an interrupt asks."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services.agent.approval_payload import (
    event_awaits_answer,
    extract_approval_registry_payload,
    is_browser_takeover_request,
    is_held_for_person_request,
    is_tool_stuck_pause,
)
from tests.support.kanban_run_pauses import HELD_APPROVAL, MIXED_APPROVAL, TOOL_APPROVAL


class TestExtractApprovalRegistryPayload:
    def test_nested_payload_passthrough(self) -> None:
        data: dict[str, object] = {
            "action_type": "skill_draft",
            "payload": {"content": "patch", "artifact_id": "a1"},
            "reason": "review",
        }
        result = extract_approval_registry_payload(data)
        assert result == {"content": "patch", "artifact_id": "a1"}

    def test_flat_semantic_dom_interrupt(self) -> None:
        expr = "document.querySelector('.pay').click()"
        data: dict[str, object] = {
            "action_type": "high_risk_dom_action",
            "tool_name": "browser_manage_tool",
            "tool_input": {"action": "evaluate", "expression": expr},
            "page_url": "https://shop.example.com",
            "reason": "Mutating JS evaluate",
        }
        result = extract_approval_registry_payload(data)
        assert result["tool_input"] == {"action": "evaluate", "expression": expr}
        assert result["page_url"] == "https://shop.example.com"
        assert result["tool_name"] == "browser_manage_tool"
        assert "action_type" not in result

    def test_empty_nested_payload_falls_back_to_flat(self) -> None:
        data: dict[str, object] = {
            "action_type": "high_risk_dom_action",
            "payload": {},
            "tool_input": {"action": "click", "ref": "e1"},
        }
        result = extract_approval_registry_payload(data)
        assert result["tool_input"] == {"action": "click", "ref": "e1"}

    def test_flat_click_interrupt_includes_element(self) -> None:
        data: dict[str, object] = {
            "action_type": "high_risk_dom_action",
            "tool_name": "browser_interact_tool",
            "tool_input": {"action": "click", "ref": "e5", "text": ""},
            "element": {"role": "button", "name": "Delete Repository", "ref": "e5"},
            "page_url": "https://github.com/settings",
            "reason": "High-risk click",
        }
        result = extract_approval_registry_payload(data)
        assert result["element"] == data["element"]
        assert result["page_url"] == "https://github.com/settings"

    def test_flat_payload_drops_none_meta_values(self) -> None:
        data: dict[str, object] = {
            "action_type": "high_risk_dom_action",
            "tool_input": {"action": "evaluate", "expression": "document.title"},
            "page_url": None,
            "reason": "read-only skipped",
        }
        result = extract_approval_registry_payload(data)
        assert "page_url" not in result
        assert result["tool_input"] == {"action": "evaluate", "expression": "document.title"}


class TestIsToolStuckPause:
    def test_the_loop_guard_interrupt_is_a_pause(self) -> None:
        assert is_tool_stuck_pause({"action_type": "tool_stuck", "tool_name": "bash_code_execute_tool"})

    def test_a_real_approval_is_not(self) -> None:
        assert not is_tool_stuck_pause({"action_type": "shell_execute", "reason": "needs a human"})

    def test_a_payload_without_an_action_type_or_a_dict_is_not(self) -> None:
        assert not is_tool_stuck_pause({})
        assert not is_tool_stuck_pause(None)
        assert not is_tool_stuck_pause("tool_stuck")


class TestEventAwaitsAnswer:
    @pytest.mark.parametrize("event_type", ["approval_required", "tool_approval_request", "clarification_required"])
    def test_an_approval_or_a_clarification_waits_on_the_user(self, event_type: str) -> None:
        assert event_awaits_answer({"type": event_type, "data": {"action_type": "shell_execute"}})

    def test_the_loop_guard_pause_waits_on_nobody(self) -> None:
        assert not event_awaits_answer({"type": "approval_required", "data": {"action_type": "tool_stuck"}})

    def test_any_other_event_does_not(self) -> None:
        assert not event_awaits_answer({"type": "message", "data": "hello"})
        assert not event_awaits_answer({"data": {}})
        assert not event_awaits_answer({"type": ["approval_required"]})

    def test_an_event_without_a_payload_still_waits(self) -> None:
        assert event_awaits_answer({"type": "clarification_required"})

    def test_an_event_object_is_read_by_its_attributes(self) -> None:
        assert event_awaits_answer(SimpleNamespace(type="tool_approval_request", data={"tool": "bash"}))
        assert not event_awaits_answer(SimpleNamespace(type="approval_required", data={"action_type": "tool_stuck"}))
        assert not event_awaits_answer(SimpleNamespace(type="message"))
        assert not event_awaits_answer("approval_required")


class TestIsBrowserTakeoverRequest:
    def test_the_interrupt_browser_ask_human_raises_is_a_takeover_request(self) -> None:
        assert is_browser_takeover_request(
            {"action_type": "browser_takeover", "tool_name": "browser_ask_human_tool", "reason": "Log in to continue"}
        )

    def test_an_approval_or_the_loop_guard_pause_is_not(self) -> None:
        assert not is_browser_takeover_request({"action_type": "high_risk_dom_action", "tool_name": "browser_click"})
        assert not is_browser_takeover_request({"action_type": "tool_stuck", "tool_name": "bash_code_execute_tool"})

    def test_a_payload_without_an_action_type_or_a_dict_is_not(self) -> None:
        assert not is_browser_takeover_request({})
        assert not is_browser_takeover_request(None)
        assert not is_browser_takeover_request("browser_takeover")


class TestIsHeldForPersonRequest:
    def test_a_card_holding_a_call_only_a_person_may_answer_is_held(self) -> None:
        assert is_held_for_person_request(HELD_APPROVAL["data"])

    def test_one_such_call_among_ordinary_ones_holds_the_card(self) -> None:
        assert is_held_for_person_request(MIXED_APPROVAL["data"])

    def test_an_ordinary_card_is_not(self) -> None:
        assert not is_held_for_person_request(TOOL_APPROVAL["data"])

    def test_a_card_that_says_it_is_not_held_or_carries_no_review_configs_is_not(self) -> None:
        assert not is_held_for_person_request({"reviewConfigs": [{"heldForPerson": False}, {}]})
        assert not is_held_for_person_request({"reviewConfigs": "heldForPerson"})
        assert not is_held_for_person_request({"actionRequests": []})

    def test_a_semantic_approval_or_something_that_is_no_dict_is_not(self) -> None:
        assert not is_held_for_person_request({"action_type": "high_risk_dom_action", "tool_name": "browser_click"})
        assert not is_held_for_person_request(None)
        assert not is_held_for_person_request([{"heldForPerson": True}])
