"""Chrome LIVE E2E: a reply the agent streams is saved to the wiki from its own button, before any reload; the reloaded reply then
leaves that same draft.

The agent path answers with a real model: the real composer sends the turn to the real server, the page draws the reply, and the
save button stages it into the wiki's pending review. Nothing between the composer and the wiki is stubbed.

Contract asserted:

* the turn is answered on the agent path: the real model replies with the token the question asked for, and the server stores that
  reply under one message id;
* pressing the reply's save button as soon as it has streamed, and confirming, stages one draft that records the stored message and
  holds the token;
* after a reload, saving the reloaded reply from its button leaves that same draft: one draft, the same id and the same text.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_wiki_agent_reply_save_live_chrome_e2e.py
"""

from __future__ import annotations

import sys
import uuid
from pathlib import Path

import pytest

_LIB = Path(__file__).resolve().parents[3] / "scripts" / "dev" / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

from cdp_chat.mcp_ui import McpChatSession  # noqa: E402

from tests.support.chrome_mcp_e2e import (  # noqa: E402
    composer,
    get_e2e_api_url,
    get_e2e_ui_url,
    open_mcp_page,
    prepare_e2e_ui_session,
    reload_mcp_page,
    wait_e2e_provider_ready,
    warm_ui_route,
)
from tests.support.e2e_lite_model_pin import pin_lite_model_for_e2e  # noqa: E402
from tests.support.e2e_provider_seed import seed_live_e2e_providers  # noqa: E402
from tests.support.wiki_chrome_turns import (  # noqa: E402
    create_chat,
    create_wiki_agent,
    save_reply_to_wiki,
    stored_assistant_message,
)

_TURN_TIMEOUT_SEC = 360.0


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
@pytest.mark.asyncio
async def test_an_agent_reply_saved_before_and_after_a_reload_stages_one_draft() -> None:
    """A real model's reply carrying a token, saved from its own button right after it streams and again after a reload."""
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    seed_live_e2e_providers(api_url)
    assert wait_e2e_provider_ready(timeout_sec=90.0), "providers are not ready: run through ./myrm-dev test -m chrome_e2e"

    suffix = uuid.uuid4().hex[:6]
    agent_id = create_wiki_agent(api_url, f"Wiki Agent Save {suffix}")
    chat_id = f"e2ewikisave{suffix}"
    create_chat(api_url, chat_id, agent_id, "Wiki agent save live E2E")
    token = f"SAVE-{uuid.uuid4().hex[:10].upper()}"

    warm_ui_route(f"/{chat_id}")
    with open_mcp_page(f"{get_e2e_ui_url().rstrip('/')}/{chat_id}", timeout_ms=120_000) as (client, page):
        composer.wait_for_composer(client, page)
        chat = McpChatSession(client, page)
        await pin_lite_model_for_e2e(chat)
        composer.send_live_message(client, page, f"Reply with this token and nothing else: {token}")
        answered = composer.wait_for_live_reply(client, page, timeout_sec=_TURN_TIMEOUT_SEC)
        reply = str(answered["reply"])
        print(f"E2E_WIKI_AGENT_SAVE_REPLY: reply={reply!r}", flush=True)
        assert token in reply, f"the model did not reply with the token: {answered}"
        stored_id, stored_text = stored_assistant_message(api_url, chat_id)
        assert token in stored_text, f"the server stored another reply: {stored_text!r}"

        before = save_reply_to_wiki(client, page, api_url, agent_id, stored_id)
        reload_mcp_page(client, page)
        after = save_reply_to_wiki(client, page, api_url, agent_id, stored_id)

    assert len(before) == 1 and token in before[0][1], f"the save before the reload did not stage the reply: {before}"
    assert after == before, f"the save after the reload staged another draft: before {before}, after {after}"
