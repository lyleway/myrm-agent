"""Chrome E2E: the Busy Input Behavior an agent saves is what its chat composer does while a turn is busy.

Run:
  ./myrm-dev test --detach -m chrome_e2e <this file>::<node>

The Capabilities tab and the API only store the choice (test_agent_busy_input_mode_settings_chrome_e2e.py); the composer is
where a user lives with it, so the consumer end is walked on the real server and page for every saved mode and for an
agent that never saved one (every agent that predates the setting acts as Redirect):
  T1 - The chat's agent hands its saved mode to the page, and the busy composer words it as that mode. A mode the agent saves
       while its chat is already open reaches that open composer too (the editor's Save is the same PUT).
  T2 - A follow-up typed while the turn is busy takes the road of its mode: Redirect tries a redirect and then a steer, Steer
       tries a steer, Queue touches neither. A turn that has not started cannot take guidance, so Redirect and Steer keep the
       follow-up in the queue instead of dropping it. Alt+Enter is the key that queues whatever the mode: it touches neither.
  T3 - Once the turn ends the queue sends the follow-up by itself, and the real model answers both turns in the order typed.

The agent is made busy with a send that waits for the project turn lock a seed holds, so how fast the model answers cannot
close the window (test_agent_busy_input_mode_running_chrome_e2e.py walks a turn that really runs). The two turns the test
lets run are answered by the real model.
"""

from __future__ import annotations

import json
import uuid

import pytest
from cdp_chat.support import get_e2e_api_url, get_e2e_ui_url

from tests.support.chrome_busy_input import (
    FIRST_TURN,
    create_agent,
    create_project_chat,
    ends_in_answer,
    open_armed_chat,
    press_alt_enter,
    release_project,
    seed_held_project,
    seed_live_providers,
    stored_messages_until,
    wait_composer,
    wait_for_queued_toast,
)
from tests.support.chrome_mcp_e2e import http_json
from tests.support.context_compaction_e2e import chat_page, locale_fragments, locale_text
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
    ("saved_mode", "changed_to", "shown_mode", "instruction_calls", "queued_toast_key", "alt_enter"),
    [
        pytest.param(None, None, "redirect", ["redirect", "steer"], "added_with_position", False, id="unset-acts-as-redirect"),
        pytest.param("redirect", None, "redirect", ["redirect", "steer"], "added_with_position", False, id="redirect"),
        pytest.param("steer", None, "steer", ["steer"], "added_with_position", False, id="steer"),
        pytest.param("queue", None, "queue", [], "added", False, id="queue"),
        pytest.param(None, "queue", "queue", [], "added", False, id="queue-saved-while-the-chat-is-open"),
        pytest.param("steer", None, "steer", [], "added", True, id="steer-agent-alt-enter-queues"),
    ],
)
def test_follow_up_typed_while_a_turn_is_busy_follows_the_saved_mode(
    saved_mode: str | None,
    changed_to: str | None,
    shown_mode: str,
    instruction_calls: list[str],
    queued_toast_key: str,
    alt_enter: bool,
) -> None:
    """Type a follow-up while a turn is busy: the composer words the saved mode, the follow-up is kept and the real model answers it.

    ``changed_to`` is a mode the agent saves after its chat is open, which the open composer must follow. ``alt_enter`` sends the
    follow-up with Alt+Enter instead of Enter.
    """
    api_url = get_e2e_api_url()
    ui_url = get_e2e_ui_url()
    endpoints = seed_live_providers(api_url)

    codeword = f"PINEAPPLE{uuid.uuid4().int % 9000 + 1000}"
    follow_up = f"Now reply with only the word {codeword}."
    chat_id = f"e2ebusymode{uuid.uuid4().hex[:8]}"
    agent_id: str | None = None
    project_id: str | None = None
    try:
        agent_id = create_agent(api_url, name=f"busy-chat-{uuid.uuid4().hex[:8]}", busy_input_mode=saved_mode)
        project_id = seed_held_project(api_url)
        create_project_chat(api_url, chat_id, agent_id, project_id)
        busy_hint = locale_text("en", "chat", "queue", "busyPlaceholder", shown_mode)
        queued_toast = locale_fragments("en", "chat", "queue", queued_toast_key)

        with chat_page(ui_url, chat_id) as (client, page, page_url):
            open_armed_chat(client, page, page_url, chat_id, agent_id)

            # T1: the saved mode (none for an agent that never saved one) reached the page through the agent the chat is bound to.
            bound = wait_composer(
                client, page, f"s.agentId === {json.dumps(agent_id)}", "the page never bound the chat's agent", timeout_sec=30.0
            )
            assert bound.get("storedMode") == saved_mode, f"the chat's agent config does not hold {saved_mode!r}: {bound}"
            if changed_to is not None:
                http_json("PUT", f"{api_url}/api/v1/user-agents/{agent_id}", {"busy_input_mode": changed_to})
                wait_composer(
                    client,
                    page,
                    f"s.storedMode === {json.dumps(changed_to)}",
                    f"the open chat kept {saved_mode!r} after its agent saved {changed_to!r}",
                    timeout_sec=20.0,
                )

            # The first turn waits for the held project lock, so the agent is busy for as long as the test wants.
            type_in_composer(client, page, page_url, FIRST_TURN)
            press_enter(client, page)
            wait_composer(client, page, "s.loading", "the first send never made the agent busy", timeout_sec=60.0)
            hinted = wait_composer(
                client,
                page,
                f"s.loading && s.placeholder === {json.dumps(busy_hint)}",
                f"a busy {shown_mode} composer must say {busy_hint!r}",
                timeout_sec=15.0,
            )

            # T2: a follow-up typed now takes the road of its mode (or of Alt+Enter) and ends up waiting in the queue.
            type_in_composer(client, page, page_url, follow_up)
            (press_alt_enter if alt_enter else press_enter)(client, page)
            shown_toast = wait_for_queued_toast(client, page, queued_toast)
            docked = wait_composer(
                client,
                page,
                f"s.dock !== null && s.dock.includes({json.dumps(codeword)})",
                "the follow-up is not in the queue dock",
                timeout_sec=15.0,
            )
            assert docked.get("loading") is True and docked.get("userMessages") == 1, (
                f"a queued follow-up must neither end nor join the running turn: {docked}"
            )
            calls = docked.get("instructionCalls")
            assert calls == instruction_calls, (
                f"a {shown_mode} composer must ask the server for {instruction_calls}, it asked {calls}"
            )
            print(
                f"E2E_BUSY_MODE_COMPOSER saved={saved_mode!r} changed_to={changed_to!r} alt_enter={alt_enter} "
                f"placeholder={hinted.get('placeholder')!r} "
                f"instruction_calls={calls} toast={shown_toast!r} dock={docked.get('dock')!r}",
                flush=True,
            )

            # T3: releasing the lock lets the first turn run; the queue then sends the follow-up on its own.
            release_project(api_url, project_id)
            messages = stored_messages_until(
                api_url,
                chat_id,
                lambda stored: ends_in_answer(stored, want=4),
                "the chat never held 4 messages ending in an answer",
            )
            wait_composer(
                client,
                page,
                "!s.loading && s.dock === null",
                "the page kept a queue or a busy state after both turns",
                timeout_sec=60.0,
            )
            toasts = read_toasts(client, page)

        roles = [message.get("role") for message in messages]
        assert roles == ["user", "assistant", "user", "assistant"], messages
        first_user, first_answer, second_user, second_answer = (str(message.get("content")) for message in messages)
        assert FIRST_TURN in first_user and follow_up in second_user, "the turns were not sent in the order they were typed"
        assert "OK" in first_answer.upper() and codeword not in first_answer, (
            f"the first turn must finish on its own prompt before the follow-up: {first_answer[:500]}"
        )
        assert codeword in second_answer, f"the queued follow-up was not answered: {second_answer[:500]}"
        assert not [toast for toast in toasts if toast.startswith("error:")], f"an error was shown: {toasts}"
        print(
            f"E2E_BUSY_MODE_COMPOSER saved={saved_mode!r} roles={roles} first={first_answer[:80]!r} "
            f"second={second_answer[:80]!r} models=basic:{endpoints.basic_model},lite:{endpoints.lite_model} toasts={toasts}",
            flush=True,
        )
    finally:
        if project_id is not None:
            release_project(api_url, project_id)
        if agent_id is not None:
            http_json("DELETE", f"{api_url}/api/v1/user-agents/{agent_id}")
