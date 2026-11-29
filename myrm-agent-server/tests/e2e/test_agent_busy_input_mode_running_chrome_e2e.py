"""Chrome E2E: guidance typed while an agent's turn is streaming reaches that turn, the way the agent's saved mode says.

Run:
  ./myrm-dev test --detach -m chrome_e2e <this file>::<node>

test_agent_busy_input_mode_chat_chrome_e2e.py walks the follow-up a turn cannot take yet (it has not started, so the follow-up
waits in the queue). Here the turn really runs: a long answer is streaming when the guidance is typed, so every mode that
guides a running turn (Redirect, Steer, and an agent that never saved one, which acts as Redirect) reaches it:
  T4 - The composer makes exactly one request, the one of its mode, and no fallback follows it; nothing is queued; the real
       model acts on the guidance; and the page ends idle.
"""

from __future__ import annotations

import uuid

import pytest
from cdp_chat.support import get_e2e_api_url, get_e2e_ui_url

from tests.support.chrome_busy_input import (
    LONG_TURN,
    STREAMING_CHARS,
    answered_with,
    create_agent,
    create_chat,
    open_armed_chat,
    queued_toasts,
    seed_live_providers,
    stored_messages_until,
    wait_composer,
)
from tests.support.chrome_mcp_e2e import http_json
from tests.support.context_compaction_e2e import chat_page, locale_text
from tests.support.context_compaction_ui import press_enter, read_toasts, type_in_composer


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
    """Type guidance while a long answer streams: the run takes it with one request, nothing is queued, the real model acts on it."""
    api_url = get_e2e_api_url()
    ui_url = get_e2e_ui_url()
    endpoints = seed_live_providers(api_url)

    codeword = f"KUMQUAT{uuid.uuid4().int % 9000 + 1000}"
    guidance = f"Change of plan: stop counting and reply with only the word {codeword}."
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

            type_in_composer(client, page, page_url, guidance)
            press_enter(client, page)
            messages = stored_messages_until(
                api_url, chat_id, lambda stored: answered_with(stored, codeword), "no assistant message acted on the guidance"
            )
            settled = wait_composer(
                client,
                page,
                "!s.loading && s.dock === null",
                "the page kept a queue or a busy state after the turn",
                timeout_sec=120.0,
            )
            toasts = read_toasts(client, page)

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
            f"models=basic:{endpoints.basic_model},lite:{endpoints.lite_model} toasts={toasts}",
            flush=True,
        )
    finally:
        if agent_id is not None:
            http_json("DELETE", f"{api_url}/api/v1/user-agents/{agent_id}")
