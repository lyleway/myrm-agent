"""Tests for the pure decisions shared by the tool setup families."""

from __future__ import annotations

import pytest
from myrm_agent_harness.toolkits.computer_use.types import (
    CLAUDE_OPUS_47_IMAGE_CONSTRAINTS,
    GPT4V_IMAGE_CONSTRAINTS,
)

from app.ai_agents.general_agent.tool_setup.common import _select_image_constraints, _should_mount_ask_question_tool


@pytest.mark.parametrize("model", ["gpt-4o", "GPT4-turbo", "o1-preview", "openai/o3-mini", "o4-mini"])
def test_openai_vision_families_use_gpt4v_constraints(model: str) -> None:
    assert _select_image_constraints(model) is GPT4V_IMAGE_CONSTRAINTS


@pytest.mark.parametrize("model", ["claude-opus-4-1", "anthropic/claude-opus-4", "Opus-4.7"])
def test_claude_opus_4_uses_its_own_constraints(model: str) -> None:
    assert _select_image_constraints(model) is CLAUDE_OPUS_47_IMAGE_CONSTRAINTS


@pytest.mark.parametrize("model", ["claude-sonnet-4", "gemini-2.5-pro", ""])
def test_other_models_fall_back_to_the_default_constraints(model: str) -> None:
    assert _select_image_constraints(model) is None


def test_structured_clarification_mounts_for_an_attended_web_chat() -> None:
    assert _should_mount_ask_question_tool(
        unattended_mode=False, channel_name="web_chat", prompt_mode="full", enable_structured_clarify=True
    )


@pytest.mark.parametrize(
    ("unattended_mode", "channel_name", "prompt_mode", "enable_structured_clarify"),
    [
        pytest.param(False, "web_chat", "full", False, id="feature-off"),
        pytest.param(True, "web_chat", "full", True, id="unattended"),
        pytest.param(False, "web_chat", "search", True, id="search-mode"),
        pytest.param(False, "telegram", "full", True, id="chat-app-channel"),
        pytest.param(False, "", "full", True, id="no-channel"),
    ],
)
def test_structured_clarification_stays_off_where_nobody_can_answer_it(
    unattended_mode: bool, channel_name: str, prompt_mode: str, enable_structured_clarify: bool
) -> None:
    assert not _should_mount_ask_question_tool(
        unattended_mode=unattended_mode,
        channel_name=channel_name,
        prompt_mode=prompt_mode,
        enable_structured_clarify=enable_structured_clarify,
    )
