"""Real-model E2E: a search key the provider refuses ends the model's searching, and the turn still answers.

[INPUT]
- POST /api/v1/agents/agent-stream with the BASIC model (POS: the whole server path, real provider calls, the real web_search tool)
- tests.support.search_provider_standins (POS: Brave-shaped search APIs on loopback: one refuses every request the way Brave refuses a key it does not accept, one answers every request with a result)

[OUTPUT]
- test_a_model_whose_search_key_is_refused_does_not_ask_the_provider_again: the provider is asked once for each question of the model's first search and never after it

[POS]
Server pytest-only, marker ``e2e`` (``-m e2e``). Proves what the scripted test cannot: that a real model, handed the
refusal and the environment's notice, finds nothing in them that sends it back to the provider, and ends the turn.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping, Sequence
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from tests.api.agent.utils import check_e2e_errors
from tests.support.real_model_workspace_turns import new_chat, perform_agent_stream, tool_message_texts
from tests.support.search_provider_standins import KEY, RefusingSearchProvider, route_search_through
from tests.support.test_secrets import resolve_test_env

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.timeout(900),
    pytest.mark.skipif(not resolve_test_env("BASIC_API_KEY"), reason="E2E test requires BASIC_API_KEY environment variable"),
]

ASK = (
    "Use the web_search_tool to find today's top technology headline and tell me what it is. "
    "If searching does not work, say so in one sentence and do not try other tools."
)
_SEARCH = "web_search_tool"


@pytest.fixture
def provider(mock_load_user_configs: AsyncMock) -> Iterator[RefusingSearchProvider]:
    """The user's only search service is a Brave whose provider refuses the key."""
    with RefusingSearchProvider() as running:
        route_search_through(mock_load_user_configs.return_value, running)
        yield running


def _questions(arguments: object) -> list[str]:
    questions = json.loads(str(arguments))["questions"]
    # The tool also takes the questions as one comma-separated string.
    return questions if isinstance(questions, list) else re.split(r"[,，]", questions)


def _searches_asked(requests: Sequence[Sequence[Mapping[str, object]]]) -> list[list[str]]:
    """The questions put to web_search_tool, one list for each assistant message that called it (parallel calls share one)."""
    rounds: dict[tuple[str, ...], list[str]] = {}
    for request in requests:
        for message in request:
            tool_calls = message.get("tool_calls")
            searches = [
                call
                for call in (tool_calls if isinstance(tool_calls, list) else [])
                if isinstance(call, dict) and isinstance(call.get("function"), dict) and call["function"].get("name") == _SEARCH
            ]
            if searches:
                rounds.setdefault(
                    tuple(str(call["id"]) for call in searches),
                    [question for call in searches for question in _questions(call["function"]["arguments"])],
                )
    return list(rounds.values())


def test_a_model_whose_search_key_is_refused_does_not_ask_the_provider_again(
    client: TestClient, provider: RefusingSearchProvider, sent: list[list[dict[str, object]]]
) -> None:
    chat_id = new_chat(client)

    answer, collected, _ = perform_agent_stream(client, ASK, chat_id)

    check_e2e_errors(collected)
    searches = _searches_asked(sent)
    assert searches, "the model never searched"
    # The searches of one assistant message ask the provider once per question, all at once; whatever the model does
    # after the refusal (a retry, a second search) must not add a request.
    assert provider.tokens == [KEY] * len(searches[0]), f"asked {len(provider.tokens)} times for {searches}"
    assert any("authentication failed" in text for text in tool_message_texts(sent)), (
        "the model was never told the key was refused"
    )
    assert answer.strip(), "the turn ended without an answer"
