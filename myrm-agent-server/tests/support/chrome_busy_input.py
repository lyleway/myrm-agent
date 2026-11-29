"""Chrome LIVE E2E support: a chat bound to an agent that saved a Busy Input Behavior, and the page reads of what its composer does while a turn is busy.

[INPUT]
- tests.support.chrome_mcp_e2e (POS: private SHPOIB backend, REST helper and the polling wait on the real page)
- tests.support.context_compaction_e2e / context_compaction_ui (POS: the chat page, the locale, the toast recorder, typing into the composer)
- tests.support.e2e_provider_seed (POS: the real model route the turns run on)
- cdp_chat.support (POS: the messages the stack under test stored for a chat)

[OUTPUT]
- FIRST_TURN / LONG_TURN / LONG_TURN_END / STREAMING_CHARS: the short prompt a busy turn starts from; the long one, the word it ends on, and the answer length that shows it streams
- FOLLOW_UP / FOLLOW_UP_ANSWER: the follow-up a scenario types while the turn is busy, and the word that shows the model answered it
- seed_live_providers(): seeds the real model route and waits until it answers
- open_armed_chat(): a chat open in English with the toast recorder and the instruction tap installed and the send path ready
- wait_composer(): polls the composer state (loading, placeholder, mode held by the page, queue dock, steer and redirect requests sent and how the turn answered them) for a condition
- stored_summary(): the chat as the server stored it, for the failure message of a wait
- press_alt_enter(): the follow-up key that always queues, which the shared press_key cannot send
- create_agent() / create_chat() / create_project_chat(): the agent that saved a mode (or none) and the chat bound to it
- seed_held_project() / release_project(): a project whose turn lock a seed holds, so a send into one of its chats waits instead of running
- wait_for_registered_turn(): the point from which the server takes steer and redirect for a turn that waits for the lock, instead of refusing them while it sets the turn up
- wait_for_queued_toast() / queued_toasts(): the info toast that says a follow-up went into the queue
- stored_messages_until() / ends_in_answer() / answered_with(): what the server stored of the chat, once it holds what a scenario waits for

[POS]
Shared by tests/e2e/test_agent_busy_input_mode_chat_chrome_e2e.py and test_agent_busy_input_mode_running_chrome_e2e.py: the scenarios
(prompts, modes, assertions) live there, the driving and reading of the page here.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable

import pytest
from cdp_chat.support import fetch_chat_messages, wait_e2e_provider_ready

from tests.support.chrome_mcp_e2e import (
    ChromeMcpClient,
    McpPage,
    http_json,
    http_json_once,
    prepare_e2e_ui_session,
    wait_for_state,
)
from tests.support.context_compaction_e2e import ensure_locale, locale_fragments, open_chat
from tests.support.context_compaction_ui import read_toasts, record_toasts
from tests.support.e2e_provider_seed import ResolvedE2ELlmEndpoints, seed_live_e2e_providers

FIRST_TURN = "Reply with only the word OK."
# A plain factual question: a model may take an arbitrary token it is told to echo for a probe of its secrets and refuse,
# and a refusal is no answer to the follow-up, while a factual question is answered by every model.
FOLLOW_UP = "Now reply with only the name of the capital of France."
FOLLOW_UP_ANSWER = "paris"
# Long enough that the answer is still streaming while a scenario types guidance and presses Enter. Without the bans on
# shortcuts and on tools a model sometimes stops after ten numbers or writes them into a file, and the turn is over before
# the page can see an answer stream.
LONG_TURN_END = "COUNT_DONE"
LONG_TURN = (
    "Count from 1 to 800 in your reply, one number per line, writing every number in full (no ellipsis, no skipping, "
    f"no file or tool), then write {LONG_TURN_END}."
)
STREAMING_CHARS = 30

_TURN_TIMEOUT_SEC = 240.0
_REGISTRATION_TIMEOUT_SEC = 60.0

# Gets the page ready to send: agent mode (fast mode needs a search service), providers loaded, the send path armed.
_SEND_READY_JS = """(async () => {
  const bridge = window.__MYRM_E2E_CHAT__;
  const bodyLength = (document.body?.innerText || '').length;
  if (!bridge) return { ready: false, reason: 'no-bridge', bodyLength };
  bridge.setActionMode?.('agent');
  bridge.prepareAutomationSend?.();
  await bridge.ensureProviders?.();
  return { ready: bridge.isSendReady?.() === true, bodyLength };
})()"""

# What the composer shows and the store holds right now. ``bodyLength`` keeps wait_for_state from reading the page as
# blank and healing it through a reload that would wipe the turn.
_COMPOSER_STATE_JS = """(() => {
  const store = window.__myrmChatStore?.getState?.();
  const input = document.querySelector('[data-chat-input]');
  const dock = document.querySelector('[data-testid="queued-messages-container"]');
  return {
    bodyLength: (document.body?.innerText || '').length,
    loading: store?.loading === true,
    placeholder: input?.getAttribute('placeholder') ?? null,
    storedMode: store?.agentConfig?.busyInputMode ?? null,
    agentId: store?.agentConfig?.agentId ?? null,
    userMessages: (store?.messages || []).filter((m) => m.role === 'user').length,
    assistantChars: String([...(store?.messages || [])].reverse().find((m) => m.role === 'assistant')?.content ?? '').length,
    dock: dock ? (dock.innerText || '').replace(/\\s+/g, ' ').trim() : null,
    instructionCalls: window.__busy_instruction_calls__ ?? [],
    instructionAnswers: window.__busy_instruction_answers__ ?? [],
    // Tells a key press that reached nothing (text lost, focus elsewhere) from a page that reloaded (the recorders are gone).
    composerText: input?.value ?? null,
    storeInput: store?.inputMessage ?? null,
    focused: document.activeElement === input,
    recorders: window.__busy_instruction_tap__ === true && Array.isArray(window.__e2eToasts),
    visibleToasts: document.querySelectorAll('[data-sonner-toast]').length,
    visibility: document.visibilityState,
  };
})()"""

# Records the steer and redirect requests the composer sends and whether the turn took each, so a scenario sees which road the
# saved mode took. The server answers HTTP 200 either way: a refusal is a ``success: false`` body, as the composer reads it.
_INSTALL_INSTRUCTION_TAP_JS = """(() => {
  if (window.__busy_instruction_tap__) return { ok: true };
  window.__busy_instruction_calls__ = [];
  window.__busy_instruction_answers__ = [];
  const original = window.fetch.bind(window);
  window.fetch = (...args) => {
    const [url, options] = args;
    const hit = /\\/agents\\/chats\\/[^/]+\\/(steer|redirect)$/.exec(String(url));
    const pending = original(...args);
    if (hit && options?.method === 'POST') {
      window.__busy_instruction_calls__.push(hit[1]);
      pending
        .then(async (response) => ((await response.clone().json())?.success !== false && response.ok ? 'accepted' : 'refused'))
        .catch(() => 'refused')
        .then((answer) => window.__busy_instruction_answers__.push(answer));
    }
    return pending;
  };
  window.__busy_instruction_tap__ = true;
  return { ok: true };
})()"""


# The shared press_key dispatches the bare key name, so a modifier has to be set on the event itself.
_PRESS_ALT_ENTER_JS = """(() => {
  const el = document.activeElement ?? document.body;
  for (const type of ['keydown', 'keyup']) {
    el.dispatchEvent(new KeyboardEvent(type, { key: 'Enter', altKey: true, bubbles: true, cancelable: true }));
  }
  return { ok: true };
})()"""


def press_alt_enter(client: ChromeMcpClient, page: McpPage) -> None:
    """Alt+Enter on the focused composer: it queues a typed message whatever Busy Input Behavior the agent saved."""
    client.evaluate(page, _PRESS_ALT_ENTER_JS, timeout_sec=15.0)


def _composer_probe(condition: str) -> str:
    """The composer state with ``ready`` set by ``condition``, a JS expression over the state ``s``."""
    return f"(() => {{ const s = {_COMPOSER_STATE_JS}; return {{ ...s, ready: {condition} }}; }})()"


def stored_summary(api_url: str, chat_id: str) -> str:
    """The chat as the server stored it, one entry per message (role, length, start), for a failure message."""
    messages = [message for message in fetch_chat_messages(chat_id, api_url=api_url) if isinstance(message, dict)]
    return json.dumps(
        [
            {
                "role": message.get("role"),
                "chars": len(str(message.get("content") or "")),
                "head": str(message.get("content") or "")[:80],
            }
            for message in messages
        ],
        ensure_ascii=False,
    )


def wait_composer(
    client: ChromeMcpClient,
    page: McpPage,
    condition: str,
    expected: str,
    *,
    timeout_sec: float,
    stored_of: tuple[str, str] | None = None,
) -> dict[str, object]:
    """The composer state once ``condition`` holds; ``expected`` names what never happened when the wait runs out.

    Polled without a page reload, which would end the busy turn under test. ``stored_of`` is the (API url, chat id) whose
    stored messages a timeout reports too, which tells a model that answered nothing from a page that lost its answer.
    """
    try:
        return wait_for_state(client, page, _composer_probe(condition), timeout_sec=timeout_sec)
    except AssertionError as error:
        stored = f"; stored={stored_summary(*stored_of)}" if stored_of else ""
        raise AssertionError(f"{expected}: {error}; toasts={read_toasts(client, page)}{stored}") from error


def _as_dict(value: object, what: str) -> dict[str, object]:
    assert isinstance(value, dict), f"{what} is not an object: {value!r}"
    return value


def seed_live_providers(api_url: str) -> ResolvedE2ELlmEndpoints:
    """The real model route the turns run on, seeded and answering."""
    prepare_e2e_ui_session(api_url)
    endpoints = seed_live_e2e_providers(api_url)
    if not wait_e2e_provider_ready(timeout_sec=90.0):
        pytest.fail("Provider not ready; verify the .env.test LLM credentials")
    return endpoints


def open_armed_chat(client: ChromeMcpClient, page: McpPage, page_url: str, chat_id: str, agent_id: str) -> None:
    """The chat open in English with the toast recorder and the instruction tap installed and the send path ready."""
    ensure_locale(client, page, "en", page_url=page_url)
    open_chat(client, page, chat_id, page_url, agent_id=agent_id)
    record_toasts(client, page)
    client.evaluate(page, _INSTALL_INSTRUCTION_TAP_JS, timeout_sec=15.0)
    wait_for_state(client, page, _SEND_READY_JS, timeout_sec=90.0)


def create_agent(api_url: str, *, name: str, busy_input_mode: str | None) -> str:
    """An agent that saved ``busy_input_mode``; ``None`` leaves the setting out, as every agent made before it existed does."""
    body: dict[str, object] = {"name": name}
    if busy_input_mode is not None:
        body["busy_input_mode"] = busy_input_mode
    created = _as_dict(_as_dict(http_json("POST", f"{api_url}/api/v1/user-agents", body), "create response").get("data"), "agent")
    agent_id = created.get("id")
    assert isinstance(agent_id, str) and agent_id, json.dumps(created, ensure_ascii=False)
    return agent_id


def create_chat(api_url: str, chat_id: str, agent_id: str) -> None:
    created = _as_dict(
        http_json(
            "POST",
            f"{api_url}/api/v1/chats/",
            {"chat_id": chat_id, "title": "Busy input mode", "agent_id": agent_id, "action_mode": "agent", "messages": []},
        ),
        "create chat response",
    )
    assert created.get("success") is True, f"create chat failed: {created}"


def create_project_chat(api_url: str, chat_id: str, agent_id: str, project_id: str) -> None:
    create_chat(api_url, chat_id, agent_id)
    moved = _as_dict(
        http_json("PATCH", f"{api_url}/api/v1/projects/chats/{chat_id}/project", {"projectId": project_id}), "move response"
    )
    assert moved.get("success") is True, f"move chat into the held project failed: {moved}"


def seed_held_project(api_url: str) -> str:
    """A project whose turn lock is held until released: a send into one of its chats waits instead of running."""
    seeded = _as_dict(http_json("POST", f"{api_url}/api/v1/projects/test/seed-turn-lock?hold_ms=0"), "seed response")
    project_id = seeded.get("project_id")
    assert isinstance(project_id, str) and project_id, seeded
    return project_id


def release_project(api_url: str, project_id: str) -> None:
    http_json("POST", f"{api_url}/api/v1/projects/test/release-turn-lock", {"project_id": project_id})


def wait_for_registered_turn(api_url: str, chat_id: str) -> None:
    """Wait until the server holds the chat's turn open for steering, which it does before the turn waits for the project lock.

    While the turn is still being set up the server refuses steer and redirect, so what a follow-up typed in that window
    meets depends on how fast the server is. From the registration on, until the lock is released, the turn takes them.
    The endpoint answers HTTP 200 either way: a ``success: false`` body means no turn is registered yet.
    """
    deadline = time.monotonic() + _REGISTRATION_TIMEOUT_SEC
    answer: object = None
    while time.monotonic() < deadline:
        _status, answer = http_json_once("GET", f"{api_url}/api/v1/agents/chats/{chat_id}/steer-metrics")
        if isinstance(answer, dict) and answer.get("success") is True:
            return
        time.sleep(0.5)
    raise AssertionError(f"the server never registered the chat's turn for steering: {answer}")


def _carries_in_order(text: str, fragments: list[str]) -> bool:
    position = 0
    for fragment in fragments:
        position = text.find(fragment, position)
        if position < 0:
            return False
        position += len(fragment)
    return True


def wait_for_queued_toast(client: ChromeMcpClient, page: McpPage, fragments: list[str]) -> str:
    """The info toast that carries ``fragments`` in order, polled without a reload (one would end the busy turn under test)."""
    deadline = time.monotonic() + 20.0
    toasts: list[str] = []
    while time.monotonic() < deadline:
        toasts = read_toasts(client, page)
        for toast in toasts:
            if toast.startswith("info: ") and _carries_in_order(toast, fragments):
                return toast
        time.sleep(0.5)
    composer = _as_dict(client.evaluate(page, _COMPOSER_STATE_JS, timeout_sec=15.0), "composer state")
    raise AssertionError(f"no info toast carried {fragments}; the page showed {toasts}; composer={composer}")


def queued_toasts(toasts: list[str]) -> list[str]:
    """The info toasts that say a follow-up went into the queue."""
    wordings = [locale_fragments("en", "chat", "queue", key) for key in ("added", "added_with_position")]
    return [
        toast for toast in toasts if toast.startswith("info: ") and any(_carries_in_order(toast, wording) for wording in wordings)
    ]


def stored_messages_until(
    api_url: str, chat_id: str, done: Callable[[list[dict[str, object]]], bool], expected: str
) -> list[dict[str, object]]:
    """The chat's stored messages once ``done`` accepts them; ``expected`` says what never showed up when the wait runs out."""
    deadline = time.monotonic() + _TURN_TIMEOUT_SEC
    messages: list[dict[str, object]] = []
    while time.monotonic() < deadline:
        messages = [message for message in fetch_chat_messages(chat_id, api_url=api_url) if isinstance(message, dict)]
        if done(messages):
            return messages
        time.sleep(2.0)
    raise AssertionError(f"{expected}: {json.dumps(messages, ensure_ascii=False)[:1500]}")


def ends_in_answer(messages: list[dict[str, object]], *, want: int) -> bool:
    return len(messages) >= want and messages[-1].get("role") == "assistant" and bool(messages[-1].get("content"))


def answered_with(messages: list[dict[str, object]], word: str) -> bool:
    """Whether an assistant message holds ``word``, in any letter case."""
    return any(message.get("role") == "assistant" and word.lower() in str(message.get("content")).lower() for message in messages)
