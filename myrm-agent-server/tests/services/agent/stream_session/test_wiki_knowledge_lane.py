"""Tests for wiki knowledge lane stream."""

from __future__ import annotations

from typing import cast

import pytest
from myrm_agent_harness.toolkits.wiki.core.types import QueryResult, WikiQueryCoverage
from myrm_agent_harness.utils.runtime.cancellation import CancellationToken

from app.ai_agents.agents import GeneralAgentParams
from app.core.types import ModelConfig
from app.services.agent.stream_session.lanes.wiki_knowledge_lane import create_wiki_knowledge_lane_stream
from app.services.wiki.knowledge_query_service import WikiKnowledgeQueryResult


def _source_entries(sources_event: dict[str, object]) -> list[dict[str, object]]:
    return cast(list[dict[str, object]], sources_event["data"])


@pytest.mark.asyncio
async def test_wiki_knowledge_lane_emits_sources_message_and_lane_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_result = WikiKnowledgeQueryResult(
        answer="Two migration plans were recorded.",
        sources=[{"path": "concepts/api.md", "filename": "api.md", "snippet": "Plan A"}],
        related_articles=["api"],
        confidence_score=0.82,
        refused=False,
        retrieval_result=QueryResult(
            question="How many migration plans?",
            answer="Two migration plans were recorded.",
            related_articles=["api"],
        ),
    )

    async def _fake_execute(**_kwargs: object) -> WikiKnowledgeQueryResult:
        return fake_result

    monkeypatch.setattr(
        "app.services.agent.stream_session.lanes.wiki_knowledge_lane.execute_wiki_knowledge_query",
        _fake_execute,
    )

    params = GeneralAgentParams(
        message_id="msg-lane-1",
        chat_id="chat-lane-1",
        agent_id="default",
        query="How many migration plans?",
        model_cfg=ModelConfig(model="test/model", api_key="k"),
        enable_wiki=True,
    )

    events = [event async for event in create_wiki_knowledge_lane_stream(params, None)]

    types = [event.get("type") for event in events]
    assert types == ["status", "sources", "message", "status", "message_end"]

    assert events[0].get("step_key") == "wiki_knowledge_lane"
    assert _source_entries(events[1])[0]["index"] == 1
    assert events[2]["data"] == fake_result.answer
    assert events[3].get("step_key") == "wiki_knowledge_lane_clear"
    assert events[4].get("execution_lane") == "wiki_knowledge"
    assert events[4].get("wiki_source_count") == 1
    # No model ran, and the chat page reads any `usage` it receives as a complete token tally.
    assert "usage" not in events[4]


@pytest.mark.asyncio
async def test_wiki_knowledge_lane_forwards_shared_context_ids_and_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured_kwargs: dict[str, object] = {}

    fake_result = WikiKnowledgeQueryResult(
        answer="Federated answer from shared vaults.",
        sources=[{"path": "concepts/guide.md", "filename": "guide.md", "snippet": "Text", "kb_name": "Shared KB"}],
        related_articles=["guide"],
        confidence_score=0.9,
        refused=False,
        retrieval_result=QueryResult(
            question="What is the shared policy?",
            answer="Federated answer from shared vaults.",
            related_articles=["guide"],
        ),
    )

    async def _inspect_execute(**kwargs: object) -> WikiKnowledgeQueryResult:
        captured_kwargs.update(kwargs)
        return fake_result

    monkeypatch.setattr(
        "app.services.agent.stream_session.lanes.wiki_knowledge_lane.execute_wiki_knowledge_query",
        _inspect_execute,
    )

    params = GeneralAgentParams(
        message_id="msg-lane-shared",
        chat_id="chat-lane-shared",
        agent_id="default",
        query="What is the shared policy?",
        model_cfg=ModelConfig(model="test/model", api_key="k"),
        enable_wiki=True,
        memory_shared_context_ids=["kb-vault-1", "kb-vault-2"],
        memory_shared_context_names={"kb-vault-1": "Shared KB"},
    )

    events = [event async for event in create_wiki_knowledge_lane_stream(params, None)]

    assert captured_kwargs.get("shared_context_ids") == ["kb-vault-1", "kb-vault-2"]
    assert events[1]["type"] == "sources"
    assert _source_entries(events[1])[0]["kb_name"] == "Shared KB"


@pytest.mark.asyncio
async def test_wiki_knowledge_lane_query_failure_yields_failed_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fail_execute(**_kwargs: object) -> WikiKnowledgeQueryResult:
        raise RuntimeError("vault unavailable")

    monkeypatch.setattr(
        "app.services.agent.stream_session.lanes.wiki_knowledge_lane.execute_wiki_knowledge_query",
        _fail_execute,
    )

    params = GeneralAgentParams(
        message_id="msg-lane-fail",
        chat_id="chat-lane-fail",
        agent_id="default",
        query="How many plans?",
        model_cfg=ModelConfig(model="test/model", api_key="k"),
        enable_wiki=True,
    )

    events = [event async for event in create_wiki_knowledge_lane_stream(params, None)]

    assert events[-1]["type"] == "message_end"
    assert events[-1].get("completion_status") == "failed"
    assert events[-1].get("execution_lane") == "wiki_knowledge"
    assert "usage" not in events[-1]


def _herd_result(*, coverage: WikiQueryCoverage | None, refused: bool = False) -> WikiKnowledgeQueryResult:
    return WikiKnowledgeQueryResult(
        answer="Three herds were recorded.",
        sources=[],
        related_articles=["herd"],
        confidence_score=0.8,
        refused=refused,
        retrieval_result=QueryResult(
            question="How many herds?",
            answer="Three herds were recorded.",
            related_articles=["herd"],
            coverage=coverage,
        ),
    )


async def _lane_message_for(monkeypatch: pytest.MonkeyPatch, result: WikiKnowledgeQueryResult) -> str:
    async def _fake_execute(**_kwargs: object) -> WikiKnowledgeQueryResult:
        return result

    monkeypatch.setattr(
        "app.services.agent.stream_session.lanes.wiki_knowledge_lane.execute_wiki_knowledge_query",
        _fake_execute,
    )
    params = GeneralAgentParams(
        message_id="msg-lane-note",
        chat_id="chat-lane-note",
        agent_id="default",
        query="How many herds?",
        model_cfg=ModelConfig(model="test/model", api_key="k"),
        enable_wiki=True,
    )

    events = [event async for event in create_wiki_knowledge_lane_stream(params, None)]

    (message,) = [event for event in events if event["type"] == "message"]
    return str(message["data"])


@pytest.mark.asyncio
async def test_the_lane_message_names_the_retrieved_pages_the_answer_was_not_built_from(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    coverage = WikiQueryCoverage(read=3, unread_pages=("herd-4", "herd-5"))

    message = await _lane_message_for(monkeypatch, _herd_result(coverage=coverage))

    assert message == (
        "Three herds were recorded.\n\n## Retrieved pages not read\nRead 3 of 5 retrieved pages. Not read: [[herd-4]], [[herd-5]]"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "result",
    [
        pytest.param(_herd_result(coverage=None), id="no-page-was-retrieved"),
        pytest.param(_herd_result(coverage=WikiQueryCoverage(read=3)), id="every-retrieved-page-was-read"),
        pytest.param(
            _herd_result(coverage=WikiQueryCoverage(read=0, unread_pages=("herd-1",)), refused=True),
            id="the-question-was-refused",
        ),
    ],
)
async def test_the_lane_message_is_the_answer_alone_when_there_is_nothing_to_report(
    monkeypatch: pytest.MonkeyPatch,
    result: WikiKnowledgeQueryResult,
) -> None:
    assert await _lane_message_for(monkeypatch, result) == result.answer


def _lane_params(*, shared_context_ids: list[str] | None = None) -> GeneralAgentParams:
    return GeneralAgentParams(
        message_id="msg-lane-edge",
        chat_id="chat-lane-edge",
        agent_id="default",
        query="How many herds?",
        model_cfg=ModelConfig(model="test/model", api_key="k"),
        enable_wiki=True,
        memory_shared_context_ids=shared_context_ids or [],
    )


@pytest.mark.asyncio
async def test_the_lane_still_answers_when_the_shared_context_names_cannot_be_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    async def _inspect_execute(**kwargs: object) -> WikiKnowledgeQueryResult:
        captured.update(kwargs)
        return _herd_result(coverage=None)

    def _database_down() -> object:
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(
        "app.services.agent.stream_session.lanes.wiki_knowledge_lane.execute_wiki_knowledge_query",
        _inspect_execute,
    )
    monkeypatch.setattr("app.database.connection.get_session", _database_down)

    events = [event async for event in create_wiki_knowledge_lane_stream(_lane_params(shared_context_ids=["kb-vault-1"]), None)]

    assert captured["context_name_map"] == {}
    assert captured["shared_context_ids"] == ["kb-vault-1"]
    assert [event["type"] for event in events] == ["status", "message", "status", "message_end"]
    assert events[-1]["completion_status"] == "success"


@pytest.mark.asyncio
async def test_a_turn_cancelled_during_the_query_sends_nothing_after_it(monkeypatch: pytest.MonkeyPatch) -> None:
    token = CancellationToken()

    async def _cancelled_while_querying(**_kwargs: object) -> WikiKnowledgeQueryResult:
        token.cancel()
        return _herd_result(coverage=None)

    monkeypatch.setattr(
        "app.services.agent.stream_session.lanes.wiki_knowledge_lane.execute_wiki_knowledge_query",
        _cancelled_while_querying,
    )

    events = [event async for event in create_wiki_knowledge_lane_stream(_lane_params(), token)]

    assert [event["type"] for event in events] == ["status"]
