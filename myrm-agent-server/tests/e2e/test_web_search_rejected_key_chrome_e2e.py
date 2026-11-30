"""Chrome E2E (Lane-C): a real model searches with a key the provider refuses, and the WebUI shows a failed search.

The user's search service is a Brave key that a provider on loopback refuses the way Brave refuses an unknown one. The
question goes through the real composer; the turn is read from both sides: the stored progress steps (what each search
reported, and how many requests ever reached the provider) and the page (the unfolded progress panel and the reply).
"""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

_LIB = Path(__file__).resolve().parents[3] / "scripts" / "dev" / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

from cdp_chat.support import fetch_config_value, put_config_value  # noqa: E402

from tests.support.chrome_chat_page_observe import wait_until_not_streaming  # noqa: E402
from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, get_e2e_api_url, get_e2e_ui_url  # noqa: E402
from tests.support.chrome_skill_hooks_composer import agent_bound, drive_chat_turn  # noqa: E402
from tests.support.chrome_skill_hooks_live_e2e import new_agent_chat, setup_auto_approving_agent  # noqa: E402
from tests.support.chrome_skill_hooks_observe import stored_messages  # noqa: E402
from tests.support.e2e_runtime_guard import E2EResourceLedger, heartbeat_once  # noqa: E402
from tests.support.refusing_search_provider import KEY, RefusingSearchProvider  # noqa: E402
from tests.support.web_fetch_chat_e2e import panel_text, read_reply_row  # noqa: E402

_SYSTEM_PROMPT = "You are a helpful assistant. Use web_search_tool when asked to look something up."
_ASK = (
    "Use the web_search_tool to find today's top technology headline and tell me what it is. "
    "If searching does not work, say so in one sentence and do not try other tools."
)
_SEARCH = "web_search_tool"
_REFUSED = "authentication failed"  # the failed search's own words for a key the provider turned down
_FINISHED_STATUSES = ("complete", "error", "cancelled")
_STORED_TURN_TIMEOUT_SEC = 300.0


def _pin_search(api_url: str, provider: RefusingSearchProvider) -> None:
    """Save the refusing provider as the only search service, unless the settings already name it."""
    configs = fetch_config_value("searchServices", api_url=api_url).get("searchServiceConfigs")
    first = configs[0] if isinstance(configs, list) and configs else None
    if not (isinstance(first, dict) and first.get("api_base") == provider.url):
        put_config_value("searchServices", provider.search_services, api_url=api_url)


@contextmanager
def _searching_through(api_url: str, provider: RefusingSearchProvider) -> Iterator[None]:
    """The user's search setting names ``provider``; the stack's own setting is put back afterwards."""
    previous = fetch_config_value("searchServices", api_url=api_url)
    _pin_search(api_url, provider)
    try:
        yield
    finally:
        put_config_value("searchServices", previous, api_url=api_url)


def _wait_finished_turn(chat_id: str, api_url: str) -> dict[str, object]:
    """The stored assistant message once its turn has ended; it must have ended complete."""
    deadline = time.monotonic() + _STORED_TURN_TIMEOUT_SEC
    while time.monotonic() < deadline:
        heartbeat_once()
        for message in reversed(stored_messages(chat_id, api_url)):
            metadata = message.get("metadata")
            if message.get("role") == "assistant" and isinstance(metadata, dict):
                if metadata.get("completionStatus") in _FINISHED_STATUSES:
                    assert metadata["completionStatus"] == "complete", f"the turn did not end complete: {message!r}"
                    return message
        time.sleep(2.0)
    raise AssertionError(f"no finished assistant turn within {_STORED_TURN_TIMEOUT_SEC}s: {stored_messages(chat_id, api_url)!r}")


def _search_steps(stored: dict[str, object]) -> list[dict[str, object]]:
    metadata = stored["metadata"]
    assert isinstance(metadata, dict), stored
    recorded = metadata.get("progressSteps")
    steps = recorded if isinstance(recorded, list) else []
    return [step for step in steps if isinstance(step, dict) and step.get("tool_name") == _SEARCH]


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_search_key_the_provider_refuses_shows_as_a_failed_search_and_the_turn_still_answers(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    """Lane-C: the refusal reaches the model and the screen as a failed search, no search goes past it, the key stays unseen."""
    api_url, ui_url = get_e2e_api_url(), get_e2e_ui_url()
    seen: dict[str, object] = {}
    with RefusingSearchProvider() as provider:
        agent_id = setup_auto_approving_agent(e2e_resource_ledger, _SYSTEM_PROMPT, ("web_search",))
        probe = new_agent_chat(tmp_path, e2e_resource_ledger, "e2ews", agent_id)
        agent_is_bound = agent_bound(agent_id)

        def before_send(client: ChromeMcpClient, page: McpPage) -> None:
            agent_is_bound(client, page)
            _pin_search(api_url, provider)  # the page's own settings sync may have replaced it since the setup

        def read_settled_turn(client: ChromeMcpClient, page: McpPage) -> None:
            seen["stored"] = _wait_finished_turn(probe.chat_id, api_url)
            wait_until_not_streaming(client, page)
            seen["row"] = read_reply_row(client, page)
            seen["panel"] = panel_text(client, page)

        with _searching_through(api_url, provider):
            drive_chat_turn(ui_url, probe, _ASK, invoke_skill=False, before_send=before_send, while_open=read_settled_turn)
        tokens = list(provider.tokens)

    stored, row, panel = seen["stored"], seen["row"], str(seen["panel"])
    assert isinstance(stored, dict) and isinstance(row, dict), seen
    steps = _search_steps(stored)
    print(f"E2E_WEB_SEARCH_REFUSED_STEPS[{probe.chat_id}]: {json.dumps(steps, ensure_ascii=False)[:1200]}", flush=True)
    print(f"E2E_WEB_SEARCH_REFUSED_TOKENS[{probe.chat_id}]: {len(tokens)} request(s) reached the provider", flush=True)
    print(f"E2E_WEB_SEARCH_REFUSED_REPLY[{probe.chat_id}]: {str(row.get('reply'))[:400]}", flush=True)
    print(f"E2E_WEB_SEARCH_REFUSED_PANEL[{probe.chat_id}]: {panel[:900]}", flush=True)

    # Every search the model made failed; the ones that reached the provider say whose fault it is, the rest were turned away.
    assert steps, f"the model made no search: {stored!r}"
    assert all(step.get("status") == "error" for step in steps), steps
    reached = [step for step in steps if _REFUSED in str(step.get("error"))]
    turned_away = [step for step in steps if step not in reached]
    assert reached, f"no search step puts the failure on the key: {steps}"
    assert all(step.get("error_category") == "circuit_breaker" for step in turned_away), turned_away

    # The provider was asked once per question of the searches that reached it, and always with the key the user saved.
    asked = sum(len(step["items"]) for step in reached if isinstance(step.get("items"), list))
    assert tokens == [KEY] * asked, f"{len(tokens)} request(s) reached the provider for {asked} refused question(s): {steps}"

    # The screen tells the same story, and the turn still ends with an answer that does not repeat the key.
    assert _REFUSED in panel, f"the progress panel does not show the refusal: {panel[:600]}"
    reply = str(row.get("reply") or "").strip()
    assert reply, row
    assert KEY not in json.dumps(stored, ensure_ascii=False) + panel + reply, "the refused key was shown"
