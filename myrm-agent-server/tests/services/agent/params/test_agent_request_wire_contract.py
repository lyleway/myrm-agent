"""AgentRequest wire contract: a turn is always answered on the POST response body."""

from app.services.agent.params.conversion.sources import resolve_config_sources
from app.services.agent.params.models import AgentRequest


def test_the_request_has_no_turn_transport_switch() -> None:
    assert "multiplexed" not in AgentRequest.model_fields


def test_a_client_that_still_sends_the_retired_flag_is_accepted_and_nothing_changes() -> None:
    plain = AgentRequest.model_validate({"message_id": "m1", "query": "hi"})
    legacy = AgentRequest.model_validate({"message_id": "m1", "query": "hi", "multiplexed": True})

    assert legacy.model_dump() == plain.model_dump()


def test_the_request_has_no_advanced_retrieval_switch() -> None:
    assert "enable_advanced_retrieval" not in AgentRequest.model_fields


def test_a_client_that_still_sends_the_advanced_retrieval_switch_is_accepted_and_nothing_changes() -> None:
    plain = AgentRequest.model_validate({"messageId": "m1", "query": "hi"})
    legacy = AgentRequest.model_validate({"messageId": "m1", "query": "hi", "enableAdvancedRetrieval": True})

    assert legacy.model_dump() == plain.model_dump()


async def test_a_retrieval_block_that_still_carries_the_reranker_resolves_to_the_embedding_alone() -> None:
    request = AgentRequest.model_validate(
        {
            "messageId": "m1",
            "retrievalDict": {
                "embeddingApplied": True,
                "embeddingConfig": {"provider": "openai", "model": "text-embedding-3-small", "apiKey": "sk-embed"},
                "rerankerApplied": True,
                "rerankerConfig": {"provider": "cohere", "model": "rerank-v3.5", "apiKey": "sk-rerank"},
                "enableAdvancedRetrieval": True,
            },
        }
    )

    sources = await resolve_config_sources(request, None)

    assert sources.embedding_cfg is not None
    assert (sources.embedding_cfg.model, sources.embedding_cfg.api_key) == ("openai/text-embedding-3-small", "sk-embed")
    assert not hasattr(sources, "reranker_cfg")


def test_a_turn_carries_the_folder_the_viewer_picked_before_the_chat_existed() -> None:
    snake = AgentRequest.model_validate({"message_id": "m1", "query": "hi", "workspace_dir": "/work/reports"})
    camel = AgentRequest.model_validate({"messageId": "m1", "query": "hi", "workspaceDir": "/work/reports"})

    assert snake.workspace_dir == "/work/reports"
    assert camel.workspace_dir == "/work/reports"
    assert AgentRequest.model_validate({"message_id": "m1"}).workspace_dir is None


def test_a_blank_folder_is_no_folder() -> None:
    blank = AgentRequest.model_validate({"message_id": "m1", "workspace_dir": "   "})
    padded = AgentRequest.model_validate({"message_id": "m1", "workspace_dir": "  /work/reports\n"})

    assert blank.workspace_dir is None
    assert padded.workspace_dir == "/work/reports"


def test_a_turn_carries_the_agreement_to_share_the_chat_with_the_agent_it_is_forced_onto() -> None:
    snake = AgentRequest.model_validate({"message_id": "m1", "force_external_agent": "codex", "external_history": True})
    camel = AgentRequest.model_validate({"messageId": "m1", "forceExternalAgent": "codex", "externalHistory": True})

    assert (snake.force_external_agent, snake.external_history) == ("codex", True)
    assert (camel.force_external_agent, camel.external_history) == ("codex", True)


def test_a_turn_that_does_not_say_otherwise_shares_nothing_with_a_new_agent() -> None:
    assert AgentRequest.model_validate({"message_id": "m1", "force_external_agent": "codex"}).external_history is False
