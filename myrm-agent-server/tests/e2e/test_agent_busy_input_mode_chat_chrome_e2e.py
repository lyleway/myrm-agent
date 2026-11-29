"""Chrome E2E: the Busy Input Behavior an agent saves is what its chat composer does while a turn is busy.

Run:
  ./myrm-dev test --detach -m chrome_e2e <this file>::<node>

The Capabilities tab and the API only store the choice (test_agent_busy_input_mode_settings_chrome_e2e.py); the composer is
where a user lives with it, so the consumer end is walked on the real server and page for every saved mode and for an
agent that never saved one (every agent that predates the setting acts as Redirect).

The agent is made busy with a send that waits for the project turn lock a seed holds, so how fast the model answers cannot
close the window. The server registers the turn for steering before it waits for the lock, and the test waits for that
registration: while the turn is still being set up the server refuses guidance, which is a race against its speed (the hook
tests cover that refusal). From the registration on, the state a follow-up lands in is fixed:
  T1 - The chat's agent hands its saved mode to the page, and the busy composer words it as that mode. A mode the agent saves
       while its chat is already open reaches that open composer too (the editor's Save is the same PUT).
  T2 - Enter on a follow-up takes the road of the mode. Redirect and Steer (and an agent that saved none, which acts as
       Redirect) hand it to the waiting turn with one request, which the turn accepts, and nothing is queued. Queue touches
       nothing and keeps it in the queue, and so does Alt+Enter whatever mode the agent saved.
  T3 - Once the lock is released the real model answers: the guidance the turn took, or the two turns in the order typed.

test_agent_busy_input_mode_running_chrome_e2e.py walks a turn that really runs.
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
    FIRST_TURN,
    answered_with,
    create_agent,
    create_project_chat,
    ends_in_answer,
    open_armed_chat,
    press_alt_enter,
    queued_toasts,
    release_project,
    seed_held_project,
    seed_live_providers,
    stored_messages_until,
    wait_composer,
    wait_for_queued_toast,
    wait_for_registered_turn,
)
from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, http_json
from tests.support.context_compaction_e2e import chat_page, locale_fragments, locale_text
from tests.support.context_compaction_ui import press_enter, read_toasts, type_in_composer
from tests.support.e2e_provider_seed import ResolvedE2ELlmEndpoints

# A plain factual question: a model may take an arbitrary token it is told to echo for a probe of its secrets and refuse,
# and a refusal is no answer to the follow-up, while a factual question is answered by every model.
FOLLOW_UP = "Now reply with only the name of the capital of France."
FOLLOW_UP_ANSWER = "paris"


class _BusyChat(NamedTuple):
    """A chat whose first turn waits for the project lock, with the server holding that turn open for steering."""

    api_url: str
    client: ChromeMcpClient
    page: McpPage
    page_url: str
    chat_id: str
    project_id: str
    endpoints: ResolvedE2ELlmEndpoints


@contextmanager
def _busy_chat(saved_mode: str | None, changed_to: str | None, shown_mode: str) -> Iterator[_BusyChat]:
    """The chat of an agent that saved ``saved_mode``, busy with a first turn that waits for the project lock.

    T1 is checked on the way: the page holds the saved mode, follows ``changed_to`` (a mode the agent saves after its chat is
    open) and words the busy composer as ``shown_mode``.
    """
    api_url = get_e2e_api_url()
    ui_url = get_e2e_ui_url()
    endpoints = seed_live_providers(api_url)
    chat_id = f"e2ebusymode{uuid.uuid4().hex[:8]}"
    agent_id: str | None = None
    project_id: str | None = None
    try:
        agent_id = create_agent(api_url, name=f"busy-chat-{uuid.uuid4().hex[:8]}", busy_input_mode=saved_mode)
        project_id = seed_held_project(api_url)
        create_project_chat(api_url, chat_id, agent_id, project_id)
        busy_hint = locale_text("en", "chat", "queue", "busyPlaceholder", shown_mode)

        with chat_page(ui_url, chat_id) as (client, page, page_url):
            open_armed_chat(client, page, page_url, chat_id, agent_id)

            # The saved mode (none for an agent that never saved one) reached the page through the agent the chat is bound to.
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
            wait_composer(
                client,
                page,
                f"s.loading && s.placeholder === {json.dumps(busy_hint)}",
                f"a busy {shown_mode} composer must say {busy_hint!r}",
                timeout_sec=15.0,
            )
            wait_for_registered_turn(api_url, chat_id)
            yield _BusyChat(api_url, client, page, page_url, chat_id, project_id, endpoints)
    finally:
        if project_id is not None:
            release_project(api_url, project_id)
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
    ("saved_mode", "shown_mode", "road"),
    [
        pytest.param(None, "redirect", "redirect", id="unset-acts-as-redirect"),
        pytest.param("redirect", "redirect", "redirect", id="redirect"),
        pytest.param("steer", "steer", "steer", id="steer"),
    ],
)
def test_guidance_typed_while_a_turn_waits_for_the_project_is_taken_by_that_turn(
    saved_mode: str | None, shown_mode: str, road: str
) -> None:
    """Press Enter on guidance while the first turn waits for the lock: one request of the saved mode is taken and acted on."""
    with _busy_chat(saved_mode, None, shown_mode) as chat:
        type_in_composer(chat.client, chat.page, chat.page_url, FOLLOW_UP)
        press_enter(chat.client, chat.page)
        taken = wait_composer(
            chat.client, chat.page, "s.instructionAnswers.length >= 1", f"the {road} request was never answered", timeout_sec=30.0
        )
        assert taken.get("instructionCalls") == [road] and taken.get("instructionAnswers") == ["accepted"], (
            f"a {shown_mode} composer must make one {road} request and the waiting turn must take it: {taken}"
        )
        assert taken.get("dock") is None and not queued_toasts(read_toasts(chat.client, chat.page)), (
            f"guidance the waiting turn took must not be queued: {taken}"
        )

        # Releasing the lock lets the turn run; it reads the guidance it took and the real model answers it.
        release_project(chat.api_url, chat.project_id)
        messages = stored_messages_until(
            chat.api_url,
            chat.chat_id,
            lambda stored: answered_with(stored, FOLLOW_UP_ANSWER),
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

    assert settled.get("instructionCalls") == [road], f"no fallback request may follow the taken {road}: {settled}"
    assert not queued_toasts(toasts), f"guidance the waiting turn took must not be queued: {toasts}"
    assert not [toast for toast in toasts if toast.startswith("error:")], f"an error was shown: {toasts}"
    answers = [str(message.get("content")) for message in messages if message.get("role") == "assistant"]
    print(
        f"E2E_BUSY_MODE_WAITING saved={saved_mode!r} instruction_calls={settled.get('instructionCalls')} "
        f"answers={settled.get('instructionAnswers')} roles={[message.get('role') for message in messages]} "
        f"answers_tail={[answer[-60:] for answer in answers]} "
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
    ("saved_mode", "changed_to", "shown_mode", "alt_enter"),
    [
        pytest.param("queue", None, "queue", False, id="queue"),
        pytest.param(None, "queue", "queue", False, id="queue-saved-while-the-chat-is-open"),
        pytest.param("steer", None, "steer", True, id="steer-agent-alt-enter-queues"),
    ],
)
def test_follow_up_typed_while_a_turn_waits_for_the_project_is_queued(
    saved_mode: str | None, changed_to: str | None, shown_mode: str, alt_enter: bool
) -> None:
    """Queue a follow-up while the first turn waits for the lock: the server is asked nothing; both turns are answered in order.

    ``changed_to`` is a mode the agent saves after its chat is open, which the open composer must follow. ``alt_enter`` sends
    the follow-up with Alt+Enter instead of Enter.
    """
    queued_toast = locale_fragments("en", "chat", "queue", "added")
    with _busy_chat(saved_mode, changed_to, shown_mode) as chat:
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
            f"a queued follow-up must neither end nor join the waiting turn: {docked}"
        )
        assert docked.get("instructionCalls") == [], f"a queued follow-up must not ask the server to steer or redirect: {docked}"
        print(
            f"E2E_BUSY_MODE_QUEUED saved={saved_mode!r} changed_to={changed_to!r} alt_enter={alt_enter} "
            f"toast={shown_toast!r} dock={docked.get('dock')!r}",
            flush=True,
        )

        # Releasing the lock lets the first turn run; the queue then sends the follow-up on its own.
        release_project(chat.api_url, chat.project_id)
        messages = stored_messages_until(
            chat.api_url,
            chat.chat_id,
            lambda stored: ends_in_answer(stored, want=4),
            "the chat never held 4 messages ending in an answer",
        )
        wait_composer(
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
    assert FIRST_TURN in first_user and FOLLOW_UP in second_user, "the turns were not sent in the order they were typed"
    assert "OK" in first_answer.upper() and FOLLOW_UP_ANSWER not in first_answer.lower(), (
        f"the first turn must finish on its own prompt before the follow-up: {first_answer[:500]}"
    )
    assert FOLLOW_UP_ANSWER in second_answer.lower(), f"the queued follow-up was not answered: {second_answer[:500]}"
    assert not [toast for toast in toasts if toast.startswith("error:")], f"an error was shown: {toasts}"
    print(
        f"E2E_BUSY_MODE_QUEUED saved={saved_mode!r} roles={roles} first={first_answer[:80]!r} second={second_answer[:80]!r} "
        f"models=basic:{chat.endpoints.basic_model},lite:{chat.endpoints.lite_model} toasts={toasts}",
        flush=True,
    )
