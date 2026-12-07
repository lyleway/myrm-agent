"""Memory tool wiring: write scope follows the channel, and the recall mode decides whether any tool is mounted.

External channels are bound-only and web chat may also write shared memory. A context-only run gets the manager
(the injected block needs it) and no memory tool. The agent's decay profile, the wiki and the conversation history
reach the manager and the harness tool factory only when the run allows them, and a failed setup leaves the agent
without memory instead of failing the run.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.language_models import BaseChatModel
from myrm_agent_harness.toolkits.memory.agent_surface.memory_search_policy import MemorySearchBackends, MemorySearchPolicy
from myrm_agent_harness.toolkits.memory.config import RecallMode
from myrm_agent_harness.toolkits.retriever.embedding.factory import EmbeddingConfig

from app.ai_agents.general_agent.tool_setup.memory import MemoryToolsMixin
from app.core.memory.adapters.types import ResolvedContextBinding


class _Host(MemoryToolsMixin):
    """The attributes ``_create_memory_tools`` reads from the agent builder."""

    def __init__(
        self,
        channel_name: str = "web_chat",
        recall_mode: RecallMode = RecallMode.HYBRID,
        *,
        embedding_config: EmbeddingConfig | None = None,
        decay_profile: str | None = None,
        enable_wiki: bool = False,
        enable_conversation_search: bool = False,
        incognito_mode: bool = False,
        lite_llm: BaseChatModel | None = None,
    ) -> None:
        self.channel_name = channel_name
        self.memory_recall_mode = recall_mode
        self.agent_id = "agent-1"
        self.embedding_config = embedding_config
        self.memory_decay_profile = decay_profile
        self.memory_require_confirmation = False
        self.memory_base_path = None
        self.enable_wiki = enable_wiki
        self.enable_conversation_search = enable_conversation_search
        self.incognito_mode = incognito_mode
        self._lite_llm = lite_llm


_BINDING = ResolvedContextBinding(
    agent_id="agent-1",
    namespaces=[],
    shared_context_ids=[],
    channel_id="channel-1",
    conversation_id="conversation-1",
)


class _Mounted:
    """What one tool setup produced: the tools it mounted and the calls it made to the manager and tool factories."""

    def __init__(self) -> None:
        self.manager = MagicMock()
        self.manager.approval_required = False
        self.tools: list[object] = []
        self.create_manager = AsyncMock(return_value=self.manager)
        self.create_tools = MagicMock(return_value=["memory_search_tool"])

    @property
    def search_policy(self) -> MemorySearchPolicy:
        policy: MemorySearchPolicy = self.create_tools.call_args.kwargs["search_policy"]
        return policy

    @property
    def search_backends(self) -> MemorySearchBackends:
        backends: MemorySearchBackends = self.create_tools.call_args.kwargs["search_backends"]
        return backends


async def _mount_memory(host: _Host) -> _Mounted:
    """Run tool setup for ``host`` against fakes of the manager and tool factories."""
    mounted = _Mounted()
    with (
        patch("myrm_agent_harness.toolkits.create_memory_tools", mounted.create_tools),
        patch("app.core.memory.adapters.setup.create_memory_manager", mounted.create_manager),
        patch("app.core.memory.adapters.setup.create_conflict_callback", MagicMock()),
    ):
        loaded = await host._create_memory_tools(mounted.tools, _BINDING)
    # Tool setup degrades to None on any error; that must not pass for a setup it never completed.
    assert loaded is mounted.manager
    return mounted


@pytest.mark.parametrize(
    ("channel_name", "allow_shared_write"),
    [
        pytest.param("web_chat", True, id="web-chat"),
        pytest.param("", True, id="no-channel"),
        pytest.param("telegram", False, id="telegram"),
        pytest.param("wechat", False, id="wechat"),
    ],
)
async def test_only_external_channels_are_kept_off_shared_memory(channel_name: str, allow_shared_write: bool) -> None:
    mounted = await _mount_memory(_Host(channel_name))
    assert mounted.search_policy.allow_shared_write is allow_shared_write


async def test_a_context_only_run_gets_the_manager_and_no_memory_tool() -> None:
    mounted = await _mount_memory(_Host(recall_mode=RecallMode.CONTEXT))

    assert mounted.tools == []
    mounted.create_tools.assert_not_called()
    assert mounted.create_manager.await_args_list[-1].kwargs["recall_mode"] is RecallMode.CONTEXT


async def test_a_hybrid_run_mounts_the_memory_tools() -> None:
    mounted = await _mount_memory(_Host(recall_mode=RecallMode.HYBRID))

    assert mounted.tools == ["memory_search_tool"]
    mounted.create_tools.assert_called_once()
    assert mounted.create_manager.await_args_list[-1].kwargs["recall_mode"] is RecallMode.HYBRID


@pytest.mark.parametrize(
    ("decay_profile", "half_life_days"),
    [(None, 90.0), ("balanced", 90.0), ("permanent", 3650.0), ("fast", 7.0)],
)
async def test_the_decay_profile_sets_the_half_life_of_a_memory(decay_profile: str | None, half_life_days: float) -> None:
    mounted = await _mount_memory(_Host(decay_profile=decay_profile))

    assert mounted.create_manager.await_args_list[-1].kwargs["time_decay_half_life_days"] == half_life_days


@pytest.mark.parametrize("embedding", [EmbeddingConfig(model="text-embedding-3-small", api_key="sk-embedding"), None])
async def test_the_manager_gets_the_embedding_of_the_run_or_none_for_keyword_recall(embedding: EmbeddingConfig | None) -> None:
    mounted = await _mount_memory(_Host(embedding_config=embedding))

    assert mounted.create_manager.await_args_list[-1].args == (_BINDING, embedding)


class TestWiki:
    @pytest.mark.parametrize(
        ("enable_wiki", "incognito_mode", "allow_wiki"),
        [(True, False, True), (False, False, False), (True, True, False)],
    )
    async def test_the_wiki_is_searchable_only_when_enabled_and_not_incognito(
        self, enable_wiki: bool, incognito_mode: bool, allow_wiki: bool
    ) -> None:
        mounted = await _mount_memory(_Host(enable_wiki=enable_wiki, incognito_mode=incognito_mode))

        assert mounted.search_policy.allow_wiki is allow_wiki

    async def test_without_a_lite_model_the_wiki_is_allowed_but_has_no_backend(self) -> None:
        mounted = await _mount_memory(_Host(enable_wiki=True))

        assert mounted.search_backends.query_wiki is None
        assert mounted.search_backends.wiki_structure is None
        assert mounted.create_manager.await_args_list[-1].kwargs["on_consolidation_complete"] is None

    async def test_a_lite_model_connects_consolidation_and_queries_to_the_agents_wiki(self) -> None:
        lite_llm = MagicMock(spec=BaseChatModel)
        structure = MagicMock(name="wiki-structure")
        answer_from_wiki = MagicMock(name="answer")
        archiver = MagicMock()
        archiver._structure = structure
        archiver.query_wiki = AsyncMock(return_value=answer_from_wiki)
        bridge = MagicMock(name="consolidation-bridge")

        with (
            patch("app.services.wiki.consolidation_bridge.make_consolidation_wiki_bridge", return_value=bridge) as make_bridge,
            patch("app.services.wiki.vault.get_wiki_archiver", return_value=archiver) as get_archiver,
        ):
            mounted = await _mount_memory(_Host(enable_wiki=True, lite_llm=lite_llm))
            query_wiki = mounted.search_backends.query_wiki
            assert query_wiki is not None
            answer = await query_wiki("what is x?")

        make_bridge.assert_called_once_with(agent_id="agent-1", llm=lite_llm)
        assert mounted.create_manager.await_args_list[-1].kwargs["on_consolidation_complete"] is bridge
        assert answer is answer_from_wiki
        archiver.query_wiki.assert_awaited_once_with("what is x?")
        assert get_archiver.call_args.kwargs == {"agent_id": "agent-1"}
        assert mounted.search_backends.wiki_structure is structure
        assert mounted.search_backends.wiki_agent_id == "agent-1"

    async def test_an_incognito_run_never_connects_the_wiki(self) -> None:
        with (
            patch("app.services.wiki.consolidation_bridge.make_consolidation_wiki_bridge") as make_bridge,
            patch("app.services.wiki.vault.get_wiki_archiver") as get_archiver,
        ):
            mounted = await _mount_memory(_Host(enable_wiki=True, incognito_mode=True, lite_llm=MagicMock(spec=BaseChatModel)))

        make_bridge.assert_not_called()
        get_archiver.assert_not_called()
        assert mounted.search_backends.query_wiki is None


class TestConversationHistory:
    @pytest.mark.parametrize(
        ("channel_name", "default_scope"),
        [("web_chat", None), ("telegram", "same_source")],
    )
    async def test_the_history_of_conversations_is_searched_in_the_scope_of_the_channel(
        self, channel_name: str, default_scope: str | None
    ) -> None:
        provider = object()

        with patch(
            "app.services.chat.conversation_search_service.ConversationHistorySearchProvider", return_value=provider
        ) as cls:
            mounted = await _mount_memory(_Host(channel_name, enable_conversation_search=True))

        cls.assert_called_once_with(current_chat_id="conversation-1", agent_id="agent-1", default_scope=default_scope)
        assert mounted.search_policy.allow_sessions is True
        assert mounted.search_backends.conversation_provider is provider

    @pytest.mark.parametrize(
        ("enable_conversation_search", "incognito_mode"),
        [(False, False), (True, True)],
    )
    async def test_no_history_is_searched_unless_enabled_and_not_incognito(
        self, enable_conversation_search: bool, incognito_mode: bool
    ) -> None:
        with patch("app.services.chat.conversation_search_service.ConversationHistorySearchProvider") as cls:
            mounted = await _mount_memory(
                _Host(enable_conversation_search=enable_conversation_search, incognito_mode=incognito_mode)
            )

        cls.assert_not_called()
        assert mounted.search_policy.allow_sessions is False
        assert mounted.search_backends.conversation_provider is None


async def test_a_failed_setup_leaves_the_agent_without_memory_instead_of_failing_the_run() -> None:
    mounted = _Mounted()
    mounted.create_manager = AsyncMock(side_effect=RuntimeError("memory store is locked"))

    with (
        patch("myrm_agent_harness.toolkits.create_memory_tools", mounted.create_tools),
        patch("app.core.memory.adapters.setup.create_memory_manager", mounted.create_manager),
        patch("app.core.memory.adapters.setup.create_conflict_callback", MagicMock()),
    ):
        loaded = await _Host()._create_memory_tools(mounted.tools, _BINDING)

    assert loaded is None
    assert mounted.tools == []
