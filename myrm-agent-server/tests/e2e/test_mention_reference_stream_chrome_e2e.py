"""Chrome LIVE E2E: real agent-stream request body carries correctly-filtered mention references.

Covers `isReferenceTokenAlive` and the inline `@wiki:` parsing of mentionReferences.ts:
- kept reference: the seeded prior chat selected through `@chat:` and left in the composer must still
  reach the agent-stream `mention_references` payload as `prior_chat`, pointing at that very chat;
- zombie reference: the same selected reference, once its text is wiped from the composer,
  must NOT leak into the payload;
- inline `@wiki:` paste: a plain `@wiki:concept` token must be parsed into a `wiki_concept`
  reference with `concept_name`.

Request bodies are captured by wrapping `window.fetch` (no product-logic mock) and turns
are sent through the real E2E bridge (live profile).
"""

from __future__ import annotations

import pytest

from tests.support.chrome_mcp_e2e import (
    composer,
    get_e2e_api_url,
    get_e2e_ui_url,
    open_mcp_page,
    prepare_e2e_ui_session,
)


def _seed() -> composer.PriorChatSeed:
    """Seed a prior chat and an empty composer chat on the runtime under test."""
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    return composer.seed_prior_chat_for_composer(api_url)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_kept_prior_chat_mention_reaches_real_stream_payload() -> None:
    """Selecting a prior chat through @chat: and keeping its token must put that chat in the real payload."""
    seed = _seed()

    with open_mcp_page(f"{get_e2e_ui_url()}{seed.composer_path}") as (client, page):
        composer.wait_for_composer(client, page)
        composer.hook_agent_stream(client, page)

        composer_value = composer.select_prior_chat_mention(client, page, seed.marker)
        assert "@chat:" in composer_value, composer_value

        # Send the full composer text (keeps the @chat: token alive) plus a plain instruction.
        composer.send_live_message(client, page, f"{composer_value} 请基于以上对话做简短总结")

        cap = composer.wait_for_stream_request(client, page)
        assert composer.sent_prior_chat_ids(cap) == [seed.prior_chat_id], cap
        assert cap.get("hasWiki") is False, cap


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_zombie_prior_chat_mention_dropped_from_real_stream_payload() -> None:
    """Deleting the @chat token after selecting it must drop prior_chat from the real payload."""
    seed = _seed()

    with open_mcp_page(f"{get_e2e_ui_url()}{seed.composer_path}") as (client, page):
        composer.wait_for_composer(client, page)
        composer.hook_agent_stream(client, page)
        composer.select_prior_chat_mention(client, page, seed.marker)

        # Wipe the composer: the selected reference is now a zombie (its token is gone).
        composer.type_composer_text(client, page, "hello from e2e")
        composer.send_live_message(client, page, "hello from e2e")

        cap = composer.wait_for_stream_request(client, page)
        assert cap.get("hasPriorChat") is False, cap
        assert cap.get("hasWiki") is False, cap


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_inline_wiki_mention_parsed_into_real_stream_payload() -> None:
    """A pasted `@wiki:Concept` token must be parsed into a wiki_concept payload reference."""
    seed = _seed()
    message = "@wiki:AlphaProject 请总结该概念"

    with open_mcp_page(f"{get_e2e_ui_url()}{seed.composer_path}") as (client, page):
        composer.wait_for_composer(client, page)
        composer.hook_agent_stream(client, page)

        composer.type_composer_text(client, page, message)
        composer.send_live_message(client, page, message)

        cap = composer.wait_for_stream_request(client, page)
        assert cap.get("hasWiki") is True, cap
        assert composer.sent_wiki_concepts(cap) == ["AlphaProject"], cap
