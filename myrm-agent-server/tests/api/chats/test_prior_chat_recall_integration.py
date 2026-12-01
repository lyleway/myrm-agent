"""Integration test: prior_chat recall SSOT seed → GET /recall/search → inject path.

[INPUT]
tests.support.minimal_app::build_minimal_app (POS: 按需挂载 API 路由的测试 app)
app.api.chats.test_fixtures.prior_chat::seed_prior_chat_fixture (POS: @chat E2E seed with a pinnable message time)

[OUTPUT]
TestPriorChatRecallIntegration: HTTP recall search matches seeded prior chat index; the seed pins the message send time, tags its messages with a marker, can open the composer chat as incognito, and is 404 outside local mode.

[POS]
Chats API 集成测。验证 @chat picker SSOT（/recall/search）与 inject 共用 recall 索引，以及 seed 的 sent_at / marker / incognito_composer 参数与非 local 模式的 404（真 DB，无 mock）。
"""

from __future__ import annotations

import asyncio
import uuid
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.services.agent.params.models import MentionReferenceRequest
from tests.support.minimal_app import build_minimal_app

app = build_minimal_app(preset="chats")


@pytest.fixture
def client(init_test_database) -> TestClient:
    return TestClient(app)


async def _seed_visible_agent(agent_id: str, *, display_name: str) -> None:
    from app.database.models.agent import Agent
    from app.platform_utils import get_session_factory

    session_factory = get_session_factory()
    async with session_factory() as db:
        db.add(
            Agent(
                id=agent_id,
                name=display_name,
                model_selection={"model": "gpt-4o-mini"},
            ),
        )
        await db.commit()


async def _is_incognito(chat_id: str) -> bool:
    from app.services.chat.chat_service import ChatService

    chat = await ChatService.get_chat_metadata(chat_id)
    assert chat is not None, chat_id
    return chat.is_incognito


class TestPriorChatRecallIntegration:
    """Verify recall search API returns seeded prior chat and inject resolves it."""

    def test_recall_search_returns_seeded_prior_chat(self, client: TestClient) -> None:
        agent_id = f"agent_{uuid.uuid4().hex[:8]}"
        asyncio.run(_seed_visible_agent(agent_id, display_name="Prior Chat Recall Integration Agent"))

        with patch("app.api.chats.test_fixtures.prior_chat.is_local_mode", return_value=True):
            seed_resp = client.post("/api/v1/chats/test/seed-prior-chat-fixture")

        assert seed_resp.status_code == 200
        seed_body = seed_resp.json()
        prior_chat_id = str(seed_body["prior_chat_id"])
        composer_chat_id = str(seed_body["composer_chat_id"])
        assert prior_chat_id.startswith("e2eprior")
        assert composer_chat_id.startswith("e2ecomp")

        search_resp = client.get(
            "/api/v1/chats/recall/search",
            params={"q": "Alpha", "limit": 20, "exclude_chat_id": composer_chat_id},
        )
        assert search_resp.status_code == 200
        payload = search_resp.json()["data"]
        items = payload["items"]
        assert payload["total"] >= 1
        assert any(item["chat_id"] == prior_chat_id for item in items)

    def test_prior_chat_inject_resolves_seeded_recall_document(self, client: TestClient) -> None:
        from app.services.agent.params.mention import _build_mention_reference_context

        agent_id = f"agent_{uuid.uuid4().hex[:8]}"
        asyncio.run(_seed_visible_agent(agent_id, display_name="Prior Chat Inject Integration Agent"))

        with patch("app.api.chats.test_fixtures.prior_chat.is_local_mode", return_value=True):
            seed_resp = client.post("/api/v1/chats/test/seed-prior-chat-fixture")

        assert seed_resp.status_code == 200
        prior_chat_id = str(seed_resp.json()["prior_chat_id"])

        context, warnings, tokens = asyncio.run(
            _build_mention_reference_context(
                [
                    MentionReferenceRequest(
                        type="prior_chat",
                        path=prior_chat_id,
                        label="@chat:Alpha project",
                    )
                ],
                "/tmp/workspace",
            )
        )

        assert 'type="prior-chat"' in context
        assert "Alpha project" in context or "Redis" in context
        assert warnings == []
        assert tokens > 0

    def test_seed_stamps_messages_at_the_pinned_instant(self, client: TestClient) -> None:
        agent_id = f"agent_{uuid.uuid4().hex[:8]}"
        asyncio.run(_seed_visible_agent(agent_id, display_name="Prior Chat Pinned Instant Agent"))

        with patch("app.api.chats.test_fixtures.prior_chat.is_local_mode", return_value=True):
            seed_resp = client.post("/api/v1/chats/test/seed-prior-chat-fixture", params={"sent_at": "2026-03-15T23:30:00Z"})

        assert seed_resp.status_code == 200
        prior_chat_id = str(seed_resp.json()["prior_chat_id"])
        search_resp = client.get("/api/v1/chats/search", params={"q": "Alpha", "limit": 20})
        assert search_resp.status_code == 200
        hits = [item for item in search_resp.json()["data"]["items"] if item["chat_id"] == prior_chat_id]
        assert [hit["sent_at"] for hit in hits] == ["2026-03-15T23:30:00+00:00"] * 2

    def test_seed_rejects_a_pinned_instant_without_an_offset(self, client: TestClient) -> None:
        with patch("app.api.chats.test_fixtures.prior_chat.is_local_mode", return_value=True):
            seed_resp = client.post("/api/v1/chats/test/seed-prior-chat-fixture", params={"sent_at": "2026-03-15T23:30:00"})

        assert seed_resp.status_code == 422
        assert "UTC offset" in seed_resp.text

    def test_seed_marker_makes_each_seed_searchable_by_itself(self, client: TestClient) -> None:
        agent_id = f"agent_{uuid.uuid4().hex[:8]}"
        asyncio.run(_seed_visible_agent(agent_id, display_name="Prior Chat Marker Agent"))

        with patch("app.api.chats.test_fixtures.prior_chat.is_local_mode", return_value=True):
            first = client.post("/api/v1/chats/test/seed-prior-chat-fixture", params={"marker": "e2emarkeraaa"})
            second = client.post("/api/v1/chats/test/seed-prior-chat-fixture", params={"marker": "e2emarkerbbb"})

        assert first.status_code == 200
        assert second.status_code == 200
        search_resp = client.get("/api/v1/chats/search", params={"q": "e2emarkeraaa", "limit": 20})
        assert search_resp.status_code == 200
        items = search_resp.json()["data"]["items"]
        assert {item["chat_id"] for item in items} == {first.json()["prior_chat_id"]}
        assert len(items) == 2

    def test_seed_rejects_a_marker_that_is_not_one_alphanumeric_token(self, client: TestClient) -> None:
        with patch("app.api.chats.test_fixtures.prior_chat.is_local_mode", return_value=True):
            seed_resp = client.post("/api/v1/chats/test/seed-prior-chat-fixture", params={"marker": "not a token"})

        assert seed_resp.status_code == 422

    def test_seed_opens_only_the_composer_chat_as_incognito_on_request(self, client: TestClient) -> None:
        agent_id = f"agent_{uuid.uuid4().hex[:8]}"
        asyncio.run(_seed_visible_agent(agent_id, display_name="Prior Chat Incognito Composer Agent"))

        with patch("app.api.chats.test_fixtures.prior_chat.is_local_mode", return_value=True):
            plain = client.post("/api/v1/chats/test/seed-prior-chat-fixture")
            private = client.post("/api/v1/chats/test/seed-prior-chat-fixture", params={"incognito_composer": "true"})

        assert plain.status_code == 200
        assert private.status_code == 200
        # The prior chat must stay referenceable: a mention refuses incognito web chats.
        flags = {
            name: asyncio.run(_is_incognito(chat_id))
            for name, chat_id in {
                "plain composer": plain.json()["composer_chat_id"],
                "incognito composer": private.json()["composer_chat_id"],
                "prior chat of the incognito seed": private.json()["prior_chat_id"],
            }.items()
        }
        assert flags == {"plain composer": False, "incognito composer": True, "prior chat of the incognito seed": False}

    @pytest.mark.parametrize(
        "params",
        [{}, {"marker": "not a token"}, {"sent_at": "not an instant"}, {"sent_at": "2026-03-15T23:30:00"}],
        ids=["plain", "bad-marker", "bad-instant", "no-offset"],
    )
    def test_seed_is_not_found_outside_local_mode_whatever_the_query_holds(
        self, client: TestClient, params: dict[str, str]
    ) -> None:
        with patch("app.api.chats.test_fixtures.prior_chat.is_local_mode", return_value=False):
            seed_resp = client.post("/api/v1/chats/test/seed-prior-chat-fixture", params=params)

        assert seed_resp.status_code == 404
