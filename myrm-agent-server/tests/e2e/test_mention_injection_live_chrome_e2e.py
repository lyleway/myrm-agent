"""Chrome LIVE E2E: what an ``@`` mention puts in front of a real model, and what the user is told when too many are attached.

The server reads every ``@`` reference of a turn itself and hands the content to the model inside that turn, so the model
answers from it without a retrieval tool, and at most ten references are read per turn: the rest are named to the model and
announced to the user. Nothing between the composer and the answer is stubbed. The real composer turns the typed tokens into
payload references, the real stream carries them to the real server, a real model answers, and the page draws the server's
warning as a toast.

Contract asserted:

* a prior chat attached with ``@chat:`` reaches the model: the reply carries a one-off code that exists nowhere but in that
  chat's messages. The chat to compose in is incognito, which mounts no memory tools, and the messages live in the database
  outside any workspace the model's file tools reach, so the turn itself is the only place the code can come from. (In an
  ordinary chat a model may search its memory instead, and a reply then proves nothing about the injection.)
* twelve ``@wiki:`` references are all sent by the page, the server reads ten and announces the two it left out, the page shows
  that announcement, and the model names exactly those two when asked which references the per-message limit skipped.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_mention_injection_live_chrome_e2e.py
"""

from __future__ import annotations

import sys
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
    wait_e2e_provider_ready,
)
from tests.support.e2e_lite_model_pin import pin_lite_model_for_e2e  # noqa: E402
from tests.support.e2e_provider_seed import seed_live_e2e_providers  # noqa: E402

_TURN_TIMEOUT_SEC = 240.0
_TOAST_TIMEOUT_SEC = 120.0

# The server reads this many references per message; the page must still send every one of them.
_READ_LIMIT = 10
_ATTACHED = 12

# A tool call would only slow the turn down: the code is in the message, and a tool the security review cannot settle in time
# waits for an approval nobody gives.
_CODE_QUESTION = (
    "Answer from the conversation I attached, without using any tool. "
    "Which reference code follows the word Ref in it? Reply with the code only."
)
_SKIPPED_QUESTION = (
    "Which of the references above did you skip because of the per-message limit, as opposed to failing to load? "
    "List only those, exactly as written, and nothing else."
)


def _seed_for_live_model(*, incognito: bool = False) -> composer.PriorChatSeed:
    """Make the runtime under test answer with a real model, then seed the prior chat and the chat to compose in."""
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    seed_live_e2e_providers(api_url)
    assert wait_e2e_provider_ready(timeout_sec=90.0), "providers are not ready: run through ./myrm-dev test -m chrome_e2e"
    return composer.seed_prior_chat_for_composer(api_url, incognito=incognito)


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
async def test_prior_chat_mention_is_read_into_the_turn_of_a_real_model() -> None:
    """A model with no memory tools, asked about an attached chat, answers with the code only that chat holds."""
    seed = _seed_for_live_model(incognito=True)

    with open_mcp_page(f"{get_e2e_ui_url().rstrip('/')}{seed.composer_path}", timeout_ms=120_000) as (client, page):
        composer.wait_for_composer(client, page)
        await pin_lite_model_for_e2e(McpChatSession(client, page))
        composer.hook_agent_stream(client, page)

        composer_value = composer.select_prior_chat_mention(client, page, seed.marker)
        assert "@chat:" in composer_value, composer_value
        composer.send_live_message(client, page, f"{composer_value} {_CODE_QUESTION}")

        sent = composer.wait_for_stream_request(client, page)
        # Checked before the turn is awaited: with either premise missing the reply proves nothing, so do not wait for it.
        assert composer.sent_incognito(sent), f"the turn was not sent as an incognito chat, so the model had memory tools: {sent}"
        assert composer.sent_prior_chat_ids(sent) == [seed.prior_chat_id], f"the page did not send the seeded chat: {sent}"
        answered = composer.wait_for_live_reply(client, page, timeout_sec=_TURN_TIMEOUT_SEC)

    reply = str(answered["reply"])
    print(f"E2E_MENTION_PRIOR_CHAT_REPLY: reply={reply!r} tools={answered['toolNames']}", flush=True)
    assert seed.marker.lower() in reply.lower(), (
        f"the reply does not carry the code {seed.marker!r} that only the attached chat holds: {answered}"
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
@pytest.mark.asyncio
async def test_references_past_the_limit_are_announced_to_the_user_and_named_by_the_model() -> None:
    """Twelve references: the page sends them all, the user is warned, and the model names the two the server left out."""
    seed = _seed_for_live_model()
    concepts = [f"ZetaNote{number:02d}" for number in range(1, _ATTACHED + 1)]
    skipped = concepts[_READ_LIMIT:]
    message = f"{' '.join(f'@wiki:{name}' for name in concepts)} {_SKIPPED_QUESTION}"
    warning = f"Only the first {_READ_LIMIT} of {_ATTACHED} references were read; {len(skipped)} skipped"

    with open_mcp_page(f"{get_e2e_ui_url().rstrip('/')}{seed.composer_path}", timeout_ms=120_000) as (client, page):
        composer.wait_for_composer(client, page)
        await pin_lite_model_for_e2e(McpChatSession(client, page))
        composer.hook_agent_stream(client, page)
        composer.watch_toasts(client, page)

        composer.type_composer_text(client, page, message)
        composer.send_live_message(client, page, message)

        sent = composer.wait_for_stream_request(client, page)
        shown = composer.wait_for_toast(client, page, warning, timeout_sec=_TOAST_TIMEOUT_SEC)
        answered = composer.wait_for_live_reply(client, page, timeout_sec=_TURN_TIMEOUT_SEC)

    sent_concepts = composer.sent_wiki_concepts(sent)
    assert sent_concepts == concepts, f"the page must send every reference and leave the limit to the server: {sent}"
    assert warning in shown, shown

    reply = str(answered["reply"])
    print(f"E2E_MENTION_OMITTED_REPLY: reply={reply!r} toast={shown!r}", flush=True)
    assert all(name in reply for name in skipped), f"the reply does not name the skipped {skipped}: {answered}"
    assert not any(name in reply for name in concepts[:_READ_LIMIT]), (
        f"the reply blames references the server did read: {answered}"
    )
