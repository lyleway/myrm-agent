"""A real Gemini, Qwen, Kimi Code or OpenCode, driven over ACP, is given the earlier messages of a chat when its session
starts over, and nothing when it continues.

The model is scripted (``FakeGeminiApi``, ``FakeOpenAiChatApi``) and keeps every request it gets, so what the tests read is
what the agent sent the model for the text the host put in ``session/prompt``. Run with ``-m integration``. An agent that
is not installed skips its tests, unless ``MYRM_CONTRACT_REQUIRE_CLIS`` names it. No login and no real model are involved.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.acp.context_brief import HISTORY_RELAYED_STATUS, BriefTurn
from myrm_agent_harness.toolkits.acp.status_updates import ContinuityStatus
from myrm_agent_harness.toolkits.acp.types import RuntimeEvent
from tests.toolkits.acp._fake_model_apis import ScriptedModelApi

from ._fakes import MemorySessionStore, continuity_notices, run_turn
from ._real_agents import SCRIPTED_AGENTS, scripted_pool

pytestmark = pytest.mark.integration

_AGENT_NAMES = sorted(SCRIPTED_AGENTS)
_EARLIER = (BriefTurn("user", "my secret fruit is plum"), BriefTurn("assistant", "Noted, plum it is."))
_PROMPT = "which fruit did I name?"
_SECOND_WORDS = "and the colour?"
_RECORD_OPENING = "<conversation_history nonce="


class _Earlier:
    """A history provider that counts how often the runtime asked it."""

    def __init__(self) -> None:
        self.asked = 0

    def __call__(self) -> Sequence[BriefTurn]:
        self.asked += 1
        return _EARLIER


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    path = tmp_path / "work"
    path.mkdir()
    return path


def _home(tmp_path: Path, name: str) -> Path:
    path = tmp_path / name
    path.mkdir()
    return path


def _strings(value: object) -> Iterator[str]:
    """Every string a request body carries, however deep, so the text is read as the model gets it and not as JSON escapes it."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _briefed_prompts(api: ScriptedModelApi, since: int = 0) -> list[str]:
    """The texts, among those the agent sent the model after its first ``since`` requests, that open with the record."""
    texts = (text for body in api.requests[since:] for text in _strings(body))
    return [text for text in texts if text.lstrip().startswith(_RECORD_OPENING)]


def _record_count(texts: list[str]) -> int:
    return sum(text.count(_RECORD_OPENING) for text in texts)


def _words_alone(texts: list[str]) -> bool:
    """Whether the new words are the whole of one block, the way a prompt the agent was sent is held."""
    return [text.strip() for text in texts if _SECOND_WORDS in text] == [_SECOND_WORDS]


def _relayed(events: list[RuntimeEvent]) -> int:
    return sum(1 for event in events if event.data.get("status") == HISTORY_RELAYED_STATUS)


@pytest.mark.parametrize("agent", _AGENT_NAMES)
async def test_a_new_session_is_given_the_earlier_messages_in_front_of_the_prompt(
    agent: str, workspace: Path, tmp_path: Path
) -> None:
    earlier = _Earlier()
    async with SCRIPTED_AGENTS[agent].api(final_text="plum") as api:
        pool = scripted_pool(agent, api, _home(tmp_path, "home"), session_store=MemorySessionStore())
        try:
            _, events = await run_turn(pool, [], workspace=workspace, prompt=_PROMPT, agent=agent, history=earlier)
        finally:
            await pool.close_all()

    (briefed, *_) = _briefed_prompts(api)
    assert earlier.asked == 1
    assert _relayed(events) == 1
    # The record is one block in front of the prompt, which the agent got exactly as the person typed it.
    assert briefed.index("my secret fruit is plum") < briefed.index("Noted, plum it is.") < briefed.rindex(_PROMPT)
    assert briefed.rstrip().endswith(f"\n\n{_PROMPT}")


@pytest.mark.parametrize("agent", _AGENT_NAMES)
async def test_a_session_that_continues_is_given_nothing_and_the_provider_is_not_asked(
    agent: str, workspace: Path, tmp_path: Path
) -> None:
    earlier = _Earlier()
    async with SCRIPTED_AGENTS[agent].api(final_text="plum") as api:
        pool = scripted_pool(agent, api, _home(tmp_path, "home"), session_store=MemorySessionStore())
        try:
            await run_turn(pool, [], workspace=workspace, prompt=_PROMPT, agent=agent, history=earlier)
            await pool.release_resident()
            earlier_requests = len(api.requests)
            _, events = await run_turn(
                pool, [], workspace=workspace, prompt=_SECOND_WORDS, agent=agent, history=earlier
            )
        finally:
            await pool.close_all()

    # An agent asks the model more than once after a turn: Qwen also asks for a memory note and a suggestion, and each of
    # those replays the conversation with the new words in it. So every request of this run that carries the words holds
    # the record at most once, and one of them holds it once with the words alone in a block: the agent's own session
    # replays the first turn, and the host adds nothing in front of the new prompt.
    run_requests = [list(_strings(request)) for request in api.requests[earlier_requests:]]
    requests_with_words = [texts for texts in run_requests if any(_SECOND_WORDS in text for text in texts)]
    assert requests_with_words, f"no request of this run carries {_SECOND_WORDS!r}"
    assert all(_record_count(texts) <= 1 for texts in requests_with_words)
    assert any(_record_count(texts) == 1 and _words_alone(texts) for texts in requests_with_words)
    assert earlier.asked == 1
    assert _relayed(events) == 0
    assert continuity_notices(events) == []


@pytest.mark.parametrize("agent", _AGENT_NAMES)
async def test_a_conversation_the_agent_no_longer_has_starts_over_with_the_earlier_messages(
    agent: str, workspace: Path, tmp_path: Path
) -> None:
    earlier = _Earlier()
    store = MemorySessionStore()
    async with SCRIPTED_AGENTS[agent].api(final_text="plum") as api:
        first = scripted_pool(agent, api, _home(tmp_path, "home"), session_store=store)
        try:
            await run_turn(first, [], workspace=workspace, prompt="remember this", agent=agent)
        finally:
            await first.close_all()
        earlier_requests = len(api.requests)

        # Another agent home knows nothing of the session the store still points at.
        second = scripted_pool(agent, api, _home(tmp_path, "other-home"), session_store=store)
        try:
            _, events = await run_turn(second, [], workspace=workspace, prompt=_PROMPT, agent=agent, history=earlier)
        finally:
            await second.close_all()

    (briefed, *_) = _briefed_prompts(api, earlier_requests)
    assert continuity_notices(events) == [ContinuityStatus.SESSION_EXPIRED]
    assert earlier.asked == 1
    assert _relayed(events) == 1
    assert briefed.index("my secret fruit is plum") < briefed.rindex(_PROMPT)
