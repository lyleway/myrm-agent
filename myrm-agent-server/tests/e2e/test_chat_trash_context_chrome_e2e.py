"""Real Chrome E2E: what deleting a chat through the WebUI does to the context the chat has left behind.

A user's chat leaves pinned files and snapshot bookmarks in the backend's context root. The sidebar's Delete only moves
the chat to the trash, so everything stays restorable; deleting it forever, or emptying the trash, takes the chat's
context with it and nobody else's. Each test clicks through the real sidebar row menu, the trash panel and their confirm
dialogs, then reads the outcome through the backend: a chat id that is recreated after its deletion comes back without
pins or bookmarks only when the old context directory is gone. One test runs a whole conversation first: the chat's
turn is answered by the real model ``.env.test`` names, through the real composer, before the chat is deleted.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_LIB = Path(__file__).resolve().parents[3] / "scripts" / "dev" / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

from cdp_chat.mcp_ui import McpChatSession  # noqa: E402

from tests.support.chrome_chat_trash import (  # noqa: E402
    act_on_trashed_chat,
    assert_context_gone,
    assert_context_held,
    chat_is_gone,
    create_chat,
    discard_chat,
    empty_trash_from_panel,
    leave_context,
    open_chat_list_page,
    open_trash_panel,
    row_is_listed,
    seed_chat_with_context,
    soft_delete_from_sidebar,
    titled_as_stored,
    trashed_ids,
)
from tests.support.chrome_mcp_e2e import (  # noqa: E402
    composer,
    get_e2e_api_url,
    get_e2e_ui_url,
    open_mcp_page,
    prepare_e2e_ui_session,
    wait_e2e_provider_ready,
    warm_ui_route,
)
from tests.support.e2e_lite_model_pin import pin_lite_model_for_e2e  # noqa: E402
from tests.support.e2e_provider_seed import seed_live_e2e_providers  # noqa: E402

_PROMPT = "Reply with the single word OK. Do not call any tool."
_TURN_TIMEOUT_SEC = 240.0


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_deleting_a_chat_forever_removes_its_context_and_only_its_own() -> None:
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    target = seed_chat_with_context(api_url, "target")
    bystander = seed_chat_with_context(api_url, "bystander")
    try:
        with open_chat_list_page() as (client, page, page_url):
            soft_delete_from_sidebar(client, page, page_url, target)
            row_is_listed(client, page, page_url, bystander, listed=True)
            # The trash keeps the chat restorable, so the chat is in the trash and not yet gone.
            assert target.chat_id in trashed_ids(api_url)

            open_trash_panel(client, page, page_url)
            act_on_trashed_chat(client, page, page_url, target, forever=True)

        assert target.chat_id not in trashed_ids(api_url)
        assert chat_is_gone(api_url, target.chat_id)
        assert_context_gone(api_url, target)
        assert_context_held(api_url, bystander)
    finally:
        discard_chat(api_url, target.chat_id)
        discard_chat(api_url, bystander.chat_id)


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_chat_restored_from_the_trash_keeps_its_context() -> None:
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    chat = seed_chat_with_context(api_url, "restored")
    try:
        with open_chat_list_page() as (client, page, page_url):
            soft_delete_from_sidebar(client, page, page_url, chat)
            open_trash_panel(client, page, page_url)
            act_on_trashed_chat(client, page, page_url, chat, forever=False)
            row_is_listed(client, page, page_url, chat, listed=True)

        assert chat.chat_id not in trashed_ids(api_url)
        assert_context_held(api_url, chat)
    finally:
        discard_chat(api_url, chat.chat_id)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE", access_scope="GLOBAL_WRITE", workload="STANDARD", private_reason="global_write_non_namespace"
)
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_emptying_the_trash_removes_the_context_of_every_trashed_chat() -> None:
    # Empty Trash disposes of every trashed chat of the backend, so it only runs against a backend of its own.
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    trashed = [seed_chat_with_context(api_url, "first"), seed_chat_with_context(api_url, "second")]
    bystander = seed_chat_with_context(api_url, "bystander")
    try:
        with open_chat_list_page() as (client, page, page_url):
            for chat in trashed:
                soft_delete_from_sidebar(client, page, page_url, chat)
            assert {chat.chat_id for chat in trashed} <= trashed_ids(api_url)

            open_trash_panel(client, page, page_url)
            empty_trash_from_panel(client, page, page_url)
            row_is_listed(client, page, page_url, bystander, listed=True)

        assert not trashed_ids(api_url)
        for chat in trashed:
            assert chat_is_gone(api_url, chat.chat_id)
            assert_context_gone(api_url, chat)
        assert_context_held(api_url, bystander)
    finally:
        for chat in (*trashed, bystander):
            discard_chat(api_url, chat.chat_id)


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.integration
@pytest.mark.timeout(600)
async def test_a_chat_the_real_model_answered_is_deleted_forever_with_its_context() -> None:
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    seed_live_e2e_providers(api_url)
    assert wait_e2e_provider_ready(timeout_sec=90.0), "providers are not ready: run through ./myrm-dev test -m chrome_e2e"
    chat = create_chat(api_url, "live", stored_turn=False)
    chat_path = f"/{chat.chat_id}"
    page_url = f"{get_e2e_ui_url().rstrip('/')}{chat_path}"
    try:
        warm_ui_route(chat_path)
        with open_mcp_page(page_url, timeout_ms=120_000) as (client, page):
            composer.wait_for_composer(client, page)
            pinned = await pin_lite_model_for_e2e(McpChatSession(client, page))
            print(f"E2E_DIAG_LIVE_MODEL: {json.dumps(pinned.get('pinned'))}", flush=True)
            composer.send_live_message(client, page, _PROMPT)
            composer.wait_for_live_reply(client, page, timeout_sec=_TURN_TIMEOUT_SEC)
            stored_reply = composer.wait_for_stored_reply(api_url, chat.chat_id, after=_PROMPT, timeout_sec=60.0)
            print(f"E2E_DIAG_LIVE_REPLY: {stored_reply[:80]!r}", flush=True)
            assert stored_reply.strip()

            # The conversation has run; what the chat leaves in the context root is what the deletion has to take.
            leave_context(api_url, chat)
            titled = titled_as_stored(api_url, chat, timeout_sec=60.0)
            soft_delete_from_sidebar(client, page, page_url, titled)
            assert chat.chat_id in trashed_ids(api_url)
            open_trash_panel(client, page, page_url)
            act_on_trashed_chat(client, page, page_url, titled, forever=True)

        assert chat_is_gone(api_url, chat.chat_id)
        assert_context_gone(api_url, chat)
    finally:
        discard_chat(api_url, chat.chat_id)
