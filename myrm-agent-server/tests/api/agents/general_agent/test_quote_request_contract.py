"""Contract: shared/config/agent_request_quote.json states how a selected passage travels in an agent-stream request.

The web client reads the same file and sends every passage verbatim as the plain-string ``quote`` of the request body
(tests ``messageRequest.quote.test.ts``), so this test is what keeps that shape honest on the server's side: each passage
goes through the real ``POST /agents/agent-stream`` route and its request model, then into the agent that runs the turn,
and every shape the old client wrote instead is refused with HTTP 422.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from myrm_agent_harness.agent.types import QuoteAttachment

from app.ai_agents.agents import AgentFactory, GeneralAgentParams
from app.core.types.business import ModelConfig
from app.services.agent.params import AgentRequest
from tests.support.minimal_app import build_minimal_app

_CONTRACT = json.loads(
    (Path(__file__).resolve().parents[5] / "shared" / "config" / "agent_request_quote.json").read_text(encoding="utf-8")
)
_PASSAGES: list[str] = _CONTRACT["passages"]
_REJECTED_SHAPES: list[object] = _CONTRACT["rejected_shapes"]

_STREAM = "/api/v1/agents/agent-stream"
_CHAT_ID = "chat-quote"
_RUN_AGENT_STREAM = "app.api.agents.general_agent.streaming.run_agent_stream"

app = build_minimal_app("agents_general")


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def _body(quote: object) -> dict[str, object]:
    """The fields every message of the web client carries, written the way the client writes them."""
    return {
        "message_id": "message-1",
        "chat_id": _CHAT_ID,
        "query": "what does this mean?",
        "action_mode": "agent",
        "quote": quote,
    }


def test_the_contract_states_passages_and_shapes_to_refuse() -> None:
    assert _PASSAGES
    assert _REJECTED_SHAPES


@pytest.mark.parametrize("passage", _PASSAGES, ids=range(len(_PASSAGES)))
def test_a_passage_the_client_sends_reaches_the_turn_unchanged(client: TestClient, passage: str) -> None:
    run = AsyncMock(return_value=JSONResponse({"accepted": True}))

    with patch(_RUN_AGENT_STREAM, run):
        response = client.post(_STREAM, json=_body(passage))

    assert response.status_code == 200
    request = run.await_args.args[0]
    assert isinstance(request, AgentRequest)
    assert request.quote == passage


@pytest.mark.parametrize("shape", _REJECTED_SHAPES, ids=range(len(_REJECTED_SHAPES)))
def test_any_other_shape_of_the_quote_is_refused_before_the_turn_starts(client: TestClient, shape: object) -> None:
    run = AsyncMock(return_value=JSONResponse({"accepted": True}))

    with patch(_RUN_AGENT_STREAM, run):
        response = client.post(_STREAM, json=_body(shape))

    assert response.status_code == 422
    assert {error["loc"][-1] for error in response.json()["detail"]} == {"quote"}
    run.assert_not_awaited()


@pytest.mark.parametrize("passage", _PASSAGES, ids=range(len(_PASSAGES)))
def test_the_passage_of_the_params_is_what_the_model_reads_as_the_quote(passage: str) -> None:
    """Params to factory to agent: a hop that dropped the passage would leave the model without the quote."""
    params = GeneralAgentParams(query="hi", model_cfg=ModelConfig(model="test-model", api_key="test-key"), quote=passage)

    context = AgentFactory.create_general_agent(params)._build_runtime_context(
        query="hi", chat_history=None, effective_chat_id=_CHAT_ID
    )

    assert context["quote_attachment"] == QuoteAttachment(source_message_id="", quoted_text=passage)
