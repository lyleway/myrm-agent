"""A real ``codex app-server`` is given the earlier messages of a chat when its thread starts over, and nothing when it continues.

The model is scripted (``FakeResponsesApi``) and keeps every request it gets; the binary and its protocol are real, so what
the tests read is what Codex sent to the model for the text the host put in ``turn/start``. Run with ``-m integration``; a
Codex that is not installed skips the tests.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.acp.context_brief import HISTORY_RELAYED_STATUS, BriefTurn
from myrm_agent_harness.toolkits.acp.types import CliSessionRecord
from tests.toolkits.acp._fake_model_apis import FakeResponsesApi
from tests.toolkits.acp._stores import RecordingStore
from tests.toolkits.acp.runtime.codex._real import codex_pool, ended_cleanly, run_turn, statuses_of, write_codex_home

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(sys.platform == "win32", reason="the stand-in model API is reached over a POSIX loopback"),
]

_UNKNOWN_THREAD = "00000000-0000-4000-8000-000000000000"
_EARLIER = (BriefTurn("user", "my secret fruit is plum"), BriefTurn("assistant", "Noted, plum it is."))
_PROMPT = "which fruit did I name?"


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


def _sent_to_the_model(api: FakeResponsesApi) -> str:
    """Everything the last request to the model carries, as the text Codex sent."""
    return json.dumps(api.requests[-1], ensure_ascii=False)


async def test_a_new_thread_is_given_the_earlier_messages_in_front_of_the_prompt(
    tmp_path: Path, workspace: Path
) -> None:
    earlier = _Earlier()
    async with FakeResponsesApi(final_text="plum") as api:
        pool = codex_pool(write_codex_home(tmp_path, api.base_url), store=RecordingStore())
        try:
            events = await run_turn(pool, workspace, prompt=_PROMPT, history=earlier)
        finally:
            await pool.close_all()

    sent = _sent_to_the_model(api)
    assert ended_cleanly(events)
    assert statuses_of(events).count(HISTORY_RELAYED_STATUS) == 1
    assert earlier.asked == 1
    assert sent.index("<conversation_history") < sent.index("my secret fruit is plum") < sent.index(_PROMPT)
    assert sent.index("Noted, plum it is.") < sent.index(_PROMPT)


async def test_a_thread_that_continues_is_given_nothing_and_the_provider_is_not_asked(
    tmp_path: Path, workspace: Path
) -> None:
    earlier = _Earlier()
    store = RecordingStore()
    async with FakeResponsesApi(final_text="plum") as api:
        env = write_codex_home(tmp_path, api.base_url)
        first = codex_pool(env, store=store)
        try:
            await run_turn(first, workspace, prompt=_PROMPT, history=earlier)
        finally:
            await first.close_all()
        asked_for_the_first = earlier.asked

        second = codex_pool(env, store=store)
        try:
            continued = await run_turn(second, workspace, prompt=_PROMPT, history=earlier)
        finally:
            await second.close_all()

    assert ended_cleanly(continued)
    assert statuses_of(continued).count(HISTORY_RELAYED_STATUS) == 0
    assert earlier.asked == asked_for_the_first == 1
    # The thread replays its first turn, record included; the second turn adds the prompt alone.
    sent = _sent_to_the_model(api)
    assert sent.count("<conversation_history nonce=") == 1
    assert sent.count(_PROMPT) == 2


async def test_a_thread_the_server_does_not_know_starts_over_with_the_earlier_messages(
    tmp_path: Path, workspace: Path
) -> None:
    earlier = _Earlier()
    store = RecordingStore()
    store.records["chat-1"] = CliSessionRecord(_UNKNOWN_THREAD, str(workspace.resolve()))
    async with FakeResponsesApi(final_text="plum") as api:
        pool = codex_pool(write_codex_home(tmp_path, api.base_url), store=store)
        try:
            events = await run_turn(pool, workspace, prompt=_PROMPT, history=earlier)
        finally:
            await pool.close_all()

    sent = _sent_to_the_model(api)
    assert ended_cleanly(events)
    assert statuses_of(events).index("session_expired") < statuses_of(events).index(HISTORY_RELAYED_STATUS)
    assert sent.index("my secret fruit is plum") < sent.index(_PROMPT)
