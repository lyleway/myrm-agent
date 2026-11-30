"""Chrome E2E: what an agent's saved Busy Input Behavior does to a follow-up typed while its turn is streaming.

Run:
  ./myrm-dev test --detach -m chrome_e2e <this file>::<node>

test_agent_busy_input_mode_chat_chrome_e2e.py walks a turn that waits for the project lock. Here the turn really runs: a long
answer is streaming when the follow-up is typed.
  T4 - Guidance (Enter in Redirect or Steer mode, or in an agent that never saved one, which acts as Redirect) reaches the run
       with exactly one request, the one of its mode, and no fallback follows it; nothing is queued; the real model acts on
       the guidance; and the page ends idle.
  T5 - A follow-up that queues (Queue mode, or Alt+Enter whatever mode the agent saved) leaves the run alone: no steer or
       redirect request, the long answer streams to its end, and the follow-up then goes out on its own and is answered.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import NamedTuple

import pytest
from cdp_chat.support import get_e2e_api_url, get_e2e_ui_url

from tests.support.chrome_busy_input import (
    FOLLOW_UP,
    FOLLOW_UP_ANSWER,
    LONG_TURN,
    LONG_TURN_END,
    STREAMING_CHARS,
    answered_with,
    create_agent,
    create_chat,
    ends_in_answer,
    open_armed_chat,
    press_alt_enter,
    queued_toasts,
    seed_live_providers,
    stored_messages_until,
    wait_composer,
    wait_for_queued_toast,
)
from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, http_json
from tests.support.context_compaction_e2e import chat_page, locale_fragments, locale_text
from tests.support.context_compaction_ui import press_enter, read_toasts, type_in_composer
from tests.support.e2e_provider_seed import ResolvedE2ELlmEndpoints


class _StreamingChat(NamedTuple):
    """A chat of an agent whose long answer is streaming, with the page ready for the follow-up."""

    api_url: str
    client: ChromeMcpClient
    page: McpPage
    page_url: str
    chat_id: str
    endpoints: ResolvedE2ELlmEndpoints


@contextmanager
def _streaming_chat(saved_mode: str | None, shown_mode: str) -> Iterator[_StreamingChat]:
    """The chat of an agent that saved ``saved_mode``, once its long answer streams and the busy composer words ``shown_mode``."""
    api_url = get_e2e_api_url()
    ui_url = get_e2e_ui_url()
    endpoints = seed_live_providers(api_url)
    chat_id = f"e2ebusyrun{uuid.uuid4().hex[:8]}"
    agent_id: str | None = None
    try:
        agent_id = create_agent(api_url, name=f"busy-run-{uuid.uuid4().hex[:8]}", busy_input_mode=saved_mode)
        create_chat(api_url, chat_id, agent_id)
        busy_hint = locale_text("en", "chat", "queue", "busyPlaceholder", shown_mode)

        with chat_page(ui_url, chat_id) as (client, page, page_url):
            open_armed_chat(client, page, page_url, chat_id, agent_id)

            type_in_composer(client, page, page_url, LONG_TURN)
            press_enter(client, page)
            streaming = wait_composer(
                client,
                page,
                f"s.loading && s.assistantChars >= {STREAMING_CHARS}",
                "the long answer never started streaming",
                timeout_sec=120.0,
                stored_of=(api_url, chat_id),
            )
            assert streaming.get("placeholder") == busy_hint, (
                f"a streaming {shown_mode} composer must say {busy_hint!r}: {streaming}"
            )
            yield _StreamingChat(api_url, client, page, page_url, chat_id, endpoints)
    finally:
        if agent_id is not None:
            http_json("DELETE", f"{api_url}/api/v1/user-agents/{agent_id}")


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
@pytest.mark.parametrize(
    ("saved_mode", "shown_mode", "instruction_call"),
    [
        pytest.param(None, "redirect", "redirect", id="unset-acts-as-redirect"),
        pytest.param("redirect", "redirect", "redirect", id="redirect"),
        pytest.param("steer", "steer", "steer", id="steer"),
    ],
)
def test_guidance_typed_while_a_turn_streams_is_taken_by_that_turn(
    saved_mode: str | None, shown_mode: str, instruction_call: str
) -> None:
    """Type guidance while a long answer streams: the run takes it with one request, nothing is queued, the model acts on it."""
    codeword = f"KUMQUAT{uuid.uuid4().int % 9000 + 1000}"
    guidance = f"Change of plan: stop counting and reply with only the word {codeword}."
    with _streaming_chat(saved_mode, shown_mode) as chat:
        type_in_composer(chat.client, chat.page, chat.page_url, guidance)
        press_enter(chat.client, chat.page)
        messages = stored_messages_until(
            chat.api_url,
            chat.chat_id,
            lambda stored: answered_with(stored, codeword),
            "no assistant message acted on the guidance",
        )
        settled = wait_composer(
            chat.client,
            chat.page,
            "!s.loading && s.dock === null",
            "the page kept a queue or a busy state after the turn",
            timeout_sec=120.0,
        )
        toasts = read_toasts(chat.client, chat.page)

    # The run took the guidance with its own request: no fallback request followed it and nothing waited in the queue.
    assert settled.get("instructionCalls") == [instruction_call], (
        f"a {shown_mode} composer must make one {instruction_call} request and no other: {settled}"
    )
    assert not queued_toasts(toasts), f"guidance the running turn took must not be queued: {toasts}"
    assert not [toast for toast in toasts if toast.startswith("error:")], f"an error was shown: {toasts}"
    answers = [str(message.get("content")) for message in messages if message.get("role") == "assistant"]
    print(
        f"E2E_BUSY_MODE_RUNNING saved={saved_mode!r} instruction_calls={settled.get('instructionCalls')} "
        f"roles={[message.get('role') for message in messages]} answers_tail={[answer[-60:] for answer in answers]} "
        f"models=basic:{chat.endpoints.basic_model},lite:{chat.endpoints.lite_model} toasts={toasts}",
        flush=True,
    )


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
@pytest.mark.parametrize(
    ("saved_mode", "shown_mode", "alt_enter"),
    [
        pytest.param("queue", "queue", False, id="queue"),
        pytest.param("steer", "steer", True, id="steer-agent-alt-enter-queues"),
    ],
)
def test_follow_up_typed_while_a_turn_streams_waits_for_it_to_finish(saved_mode: str, shown_mode: str, alt_enter: bool) -> None:
    """Queue a follow-up while a long answer streams: the run is left alone to its end, then the follow-up is answered.

    ``alt_enter`` sends the follow-up with Alt+Enter instead of Enter, which queues whatever mode the agent saved.
    """
    queued_toast = locale_fragments("en", "chat", "queue", "added")
    with _streaming_chat(saved_mode, shown_mode) as chat:
        type_in_composer(chat.client, chat.page, chat.page_url, FOLLOW_UP)
        (press_alt_enter if alt_enter else press_enter)(chat.client, chat.page)
        shown_toast = wait_for_queued_toast(chat.client, chat.page, queued_toast)
        docked = wait_composer(
            chat.client,
            chat.page,
            f"s.dock !== null && s.dock.includes({json.dumps(FOLLOW_UP)})",
            "the follow-up is not in the queue dock",
            timeout_sec=15.0,
        )
        assert docked.get("loading") is True and docked.get("userMessages") == 1, (
            f"a queued follow-up must neither end nor join the streaming run: {docked}"
        )
        assert docked.get("instructionCalls") == [], f"a queued follow-up must not ask the server to steer or redirect: {docked}"

        # The run streams on to its end; the queue then sends the follow-up on its own.
        messages = stored_messages_until(
            chat.api_url,
            chat.chat_id,
            lambda stored: ends_in_answer(stored, want=4),
            "the chat never held 4 messages ending in an answer",
        )
        settled = wait_composer(
            chat.client,
            chat.page,
            "!s.loading && s.dock === null",
            "the page kept a queue or a busy state after both turns",
            timeout_sec=60.0,
        )
        toasts = read_toasts(chat.client, chat.page)

    roles = [message.get("role") for message in messages]
    assert roles == ["user", "assistant", "user", "assistant"], messages
    first_user, first_answer, second_user, second_answer = (str(message.get("content")) for message in messages)
    assert LONG_TURN in first_user and FOLLOW_UP in second_user, "the turns were not sent in the order they were typed"
    assert LONG_TURN_END in first_answer and FOLLOW_UP_ANSWER not in first_answer.lower(), (
        f"the queued follow-up must let the running answer finish on its own prompt: ...{first_answer[-300:]}"
    )
    assert FOLLOW_UP_ANSWER in second_answer.lower(), f"the queued follow-up was not answered: {second_answer[:500]}"
    assert settled.get("instructionCalls") == [], f"a queued follow-up must not ask the server to steer or redirect: {settled}"
    assert not [toast for toast in toasts if toast.startswith("error:")], f"an error was shown: {toasts}"
    print(
        f"E2E_BUSY_MODE_RUNNING_QUEUED saved={saved_mode!r} alt_enter={alt_enter} toast={shown_toast!r} "
        f"dock={docked.get('dock')!r} roles={roles} first_tail={first_answer[-40:]!r} second={second_answer[:80]!r} "
        f"models=basic:{chat.endpoints.basic_model},lite:{chat.endpoints.lite_model} toasts={toasts}",
        flush=True,
    )
