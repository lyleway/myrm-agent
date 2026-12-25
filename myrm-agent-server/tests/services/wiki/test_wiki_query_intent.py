"""Tests for wiki knowledge query intent gate."""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

import pytest
from fastapi import Request
from myrm_agent_harness.agent.streaming.stream_buffer import GlobalStreamRegistry
from myrm_agent_harness.utils.runtime.cancellation import CancellationToken

from app.ai_agents.agents import GeneralAgentParams
from app.core.types import ModelConfig
from app.services.agent.params import MultimodalQuery
from app.services.agent.params.models import AgentRequest
from app.services.agent.stream_session.stream_session_types import AgentStreamSession
from app.services.agent.streaming_support.stream_collector import StreamContentCollector
from app.services.wiki.wiki_query_intent import matches_wiki_query_intent, should_use_wiki_knowledge_lane


@dataclass
class _FakeCollector:
    def feed_event(self, _event: dict[str, object]) -> None:
        return None


def _session(
    *,
    query: MultimodalQuery = "上周 API 迁移方案有几个？",
    enable_wiki: bool = True,
    action_mode: str = "agent",
    agent_id: str = "default",
    request_fields: dict[str, object] | None = None,
    params_incognito: bool = False,
) -> AgentStreamSession:
    request = AgentRequest.model_validate(
        {
            "message_id": "msg-wiki-lane",
            "chat_id": "chat-wiki-lane",
            "agent_id": agent_id,
            "query": query,
            "action_mode": action_mode,
            "enable_memory": False,
            **(request_fields or {}),
        }
    )
    params = GeneralAgentParams(
        message_id="msg-wiki-lane",
        chat_id="chat-wiki-lane",
        agent_id=agent_id,
        query=query,
        model_cfg=ModelConfig(model="test/model", api_key="k"),
        enable_wiki=enable_wiki,
        incognito_mode=params_incognito,
    )
    return AgentStreamSession(
        request=request,
        http_request=cast(Request, None),
        params=params,
        cancel_token=CancellationToken(),
        steering_token=None,
        routing_tier=None,
        context_warnings=[],
        archive_restore_results=[],
        registry=cast(GlobalStreamRegistry, object()),
        collector=cast(StreamContentCollector, _FakeCollector()),
        goal_provider=None,
        extra_context={},
    )


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("上周 API 迁移方案有几个？", True),
        ("What is revenue growth?", True),
        ("How many migration plans were discussed?", True),
        ("统计一下 wiki 里的 API 条目数量", True),
        ("import this PDF into wiki", False),
        ("请编译 wiki vault", False),
        ("run wiki_maintain on the vault", False),
        ("写一段 Python 脚本", False),
        ("hello", False),
        # An interrogative or a counting word admits the text without a question mark.
        ("what is revenue growth", True),
        ("上周 API 迁移方案有几个", True),
        ("Total revenue for 2025", True),
        # A command anywhere in the text excludes it, question mark or not.
        ("How do I compile the wiki?", False),
        # Nothing, or more than 800 characters, is not a question.
        ("", False),
        ("   ", False),
        ("a" * 799 + "?", True),
        ("a" * 800 + "?", False),
    ],
)
def test_matches_wiki_query_intent(question: str, expected: bool) -> None:
    assert matches_wiki_query_intent(question) is expected


def _vault_with_content(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.services.wiki.wiki_query_intent.is_vault_ready",
        lambda _agent_id=None, shared_context_ids=None: True,
    )
    monkeypatch.setattr(
        "app.services.wiki.wiki_query_intent.vault_has_wiki_content",
        lambda _agent_id=None, shared_context_ids=None: True,
    )


def test_should_use_wiki_knowledge_lane_rejects_fast_mode() -> None:
    session = _session(action_mode="fast")
    assert should_use_wiki_knowledge_lane(session) is False


def test_should_use_wiki_knowledge_lane_rejects_when_wiki_disabled() -> None:
    session = _session(enable_wiki=False)
    assert should_use_wiki_knowledge_lane(session) is False


def test_should_use_wiki_knowledge_lane_accepts_with_vault_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _vault_with_content(monkeypatch)

    session = _session()
    assert should_use_wiki_knowledge_lane(session) is True


@pytest.mark.parametrize(
    ("request_fields", "expected"),
    [
        pytest.param({}, True, id="a-plain-question"),
        pytest.param({"incognito_mode": True}, False, id="incognito-chat"),
        pytest.param({"use_workflow": True}, False, id="workflow-turn"),
        pytest.param({"resume_value": {"approved": True}}, False, id="resumed-workflow"),
        pytest.param({"workflow_template_id": "tpl-weekly-report"}, False, id="pinned-workflow-template"),
        pytest.param({"blueprint_id": "bp-researcher"}, False, id="blueprint-turn"),
        pytest.param({"ephemeral_subagents": {"helper": {}}}, False, id="ephemeral-subagents"),
        pytest.param(
            {"mention_references": [{"type": "url", "url": "https://example.com/doc"}]},
            False,
            id="mentioned-reference",
        ),
        pytest.param({"uploaded_file_ids": ["file-1"]}, False, id="uploaded-file"),
    ],
)
def test_should_use_wiki_knowledge_lane_admits_only_a_plain_question_turn(
    monkeypatch: pytest.MonkeyPatch,
    request_fields: dict[str, object],
    expected: bool,
) -> None:
    _vault_with_content(monkeypatch)

    assert should_use_wiki_knowledge_lane(_session(request_fields=request_fields)) is expected


def test_should_use_wiki_knowledge_lane_rejects_an_incognito_agent_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    _vault_with_content(monkeypatch)

    assert should_use_wiki_knowledge_lane(_session(params_incognito=True)) is False


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        pytest.param([{"type": "text", "text": "How many plans?"}], True, id="text-parts-only"),
        pytest.param(
            [
                {"type": "text", "text": "How many plans?"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
            ],
            False,
            id="an-image-part",
        ),
        pytest.param("   ", False, id="blank-question"),
        pytest.param("hello", False, id="not-a-question"),
    ],
)
def test_should_use_wiki_knowledge_lane_judges_the_question_text(
    monkeypatch: pytest.MonkeyPatch,
    query: MultimodalQuery,
    expected: bool,
) -> None:
    _vault_with_content(monkeypatch)

    assert should_use_wiki_knowledge_lane(_session(query=query)) is expected


def test_should_use_wiki_knowledge_lane_rejects_a_vault_that_is_not_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.services.wiki.wiki_query_intent.is_vault_ready",
        lambda _agent_id=None, shared_context_ids=None: False,
    )
    monkeypatch.setattr(
        "app.services.wiki.wiki_query_intent.vault_has_wiki_content",
        lambda _agent_id=None, shared_context_ids=None: True,
    )

    assert should_use_wiki_knowledge_lane(_session()) is False


def test_should_use_wiki_knowledge_lane_accepts_when_primary_empty_but_shared_vault_has_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_vault_content(agent_id: str | None = None, shared_context_ids: list[str] | None = None) -> bool:
        return bool(shared_context_ids and "kb-shared-handbook" in shared_context_ids)

    monkeypatch.setattr(
        "app.services.wiki.wiki_query_intent.is_vault_ready",
        lambda _agent_id=None, shared_context_ids=None: True,
    )
    monkeypatch.setattr(
        "app.services.wiki.wiki_query_intent.vault_has_wiki_content",
        fake_vault_content,
    )

    # 主库为空，未挂载知识库 -> 拒绝
    session_no_shared = _session(agent_id="new_agent")
    assert should_use_wiki_knowledge_lane(session_no_shared) is False

    # 主库为空，但挂载了共享知识库 -> 准入
    session_with_shared = _session(agent_id="new_agent")
    session_with_shared.params.memory_shared_context_ids = ["kb-shared-handbook"]
    assert should_use_wiki_knowledge_lane(session_with_shared) is True
