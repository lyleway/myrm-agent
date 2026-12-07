"""A voice turn is built from the user's saved configuration and the profile of the agent that answers it.

The saved configuration decides the default model and the fallback chains, the profile may swap the model, narrow the MCP
servers, add to the instructions, and the recent transcript is carried into the query. These tests run the real assembly
with only the configuration and profile readers replaced.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.api.voice.agent_bridge.common import _MAX_TRANSCRIPT_HISTORY, _VOICE_SYSTEM_SUFFIX, _TranscriptEntry
from app.core.channel_bridge.config_loader import UserConfigs
from app.core.types import MCPServerConfig, ModelConfig
from app.services.agent.profile.profile_resolver import ResolvedAgentProfile
from tests.support.voice_bridge import make_bridge

_DEFAULT_MODEL = ModelConfig(model="test/model", api_key="test-key")
_NO_FALLBACKS: tuple[ModelConfig | None, ModelConfig | None] = (None, None)


def _configs() -> UserConfigs:
    return UserConfigs(
        model_cfg=_DEFAULT_MODEL,
        search_cfg=None,
        search_is_user_configured=False,
        retrieval_dict=None,
        personal_settings_dict=None,
        mcp_dict=None,
        providers_dict={},
    )


def _profile(**fields: object) -> ResolvedAgentProfile:
    base: dict[str, object] = {"agent_id": "test-agent", "skill_ids": (), "mcp_ids": (), "enabled_builtin_tools": ("file_read",)}
    return ResolvedAgentProfile(**{**base, **fields})  # type: ignore[arg-type]


def _mcp(name: str) -> MCPServerConfig:
    return MCPServerConfig(name=name, type="stdio", command="echo")


@contextmanager
def _saved(
    *,
    profile: ResolvedAgentProfile | None = None,
    configs: UserConfigs | Exception | None = None,
    instructions: str = "",
    mcp_servers: list[MCPServerConfig] | None = None,
    explicit_fallbacks: tuple[ModelConfig | None, ModelConfig | None] = _NO_FALLBACKS,
    chains: tuple[list[ModelConfig], list[ModelConfig]] = ([], []),
) -> Iterator[None]:
    """Replace the readers of the saved configuration, the agent profile, and the provider-derived parsers."""
    resolver = MagicMock()
    resolver.resolve = AsyncMock(return_value=profile)
    saved = configs if configs is not None else _configs()
    load = AsyncMock(side_effect=saved) if isinstance(saved, Exception) else AsyncMock(return_value=saved)
    with (
        patch("app.core.channel_bridge.config_loader.load_user_configs", load),
        patch("app.services.agent.profile.profile_resolver.get_agent_profile_resolver", return_value=resolver),
        patch("app.core.channel_bridge.config_parsers.verify_search_service_available", AsyncMock(return_value=False)),
        patch("app.core.channel_bridge.config_parsers.extract_user_instructions", return_value=instructions),
        patch("app.core.channel_bridge.config_parsers.extract_mcp_configs", return_value=mcp_servers),
        patch("app.core.channel_bridge.config_parsers.extract_fallback_model_configs", return_value=explicit_fallbacks),
        patch("app.core.channel_bridge.config_parsers.resolve_chat_fallback_chains_from_providers", return_value=chains),
    ):
        yield


async def test_unreadable_configs_end_the_turn_before_any_params_are_built() -> None:
    with _saved(configs=RuntimeError("database is locked")):
        assert await make_bridge()._build_agent_params("hello") is None


class TestModel:
    async def test_the_default_model_answers_when_the_profile_names_none(self) -> None:
        with _saved(profile=_profile()):
            params = await make_bridge()._build_agent_params("hello")

        assert params is not None
        assert params.model_cfg.model == "test/model"

    async def test_the_profiles_own_model_replaces_the_default(self) -> None:
        own = ModelConfig(model="openai/gpt-4o-mini", api_key="own-key")

        with (
            _saved(profile=_profile(model="openai/gpt-4o-mini")),
            patch("app.core.channel_bridge.model_resolver.resolve_model_config", return_value=own) as resolve,
        ):
            params = await make_bridge()._build_agent_params("hello")

        assert params is not None
        assert (params.model_cfg.model, params.model_cfg.api_key) == ("openai/gpt-4o-mini", "own-key")
        resolve.assert_called_once_with({}, model_override="openai/gpt-4o-mini")


class TestFallbackChains:
    async def test_the_head_of_each_chain_stands_in_when_no_single_fallback_is_saved(self) -> None:
        main_chain = [ModelConfig(model="a/main", api_key="k"), ModelConfig(model="b/main", api_key="k")]
        lite_chain = [ModelConfig(model="a/lite", api_key="k")]

        with _saved(chains=(main_chain, lite_chain)):
            params = await make_bridge()._build_agent_params("hello")

        assert params is not None
        assert params.fallback_model_cfgs == main_chain
        assert params.fallback_model_cfg == main_chain[0]
        assert params.fallback_lite_model_cfgs == lite_chain
        assert params.fallback_lite_model_cfg == lite_chain[0]

    async def test_a_saved_single_fallback_is_kept_over_the_head_of_the_chain(self) -> None:
        saved_main = ModelConfig(model="saved/main", api_key="k")
        saved_lite = ModelConfig(model="saved/lite", api_key="k")
        main_chain = [ModelConfig(model="a/main", api_key="k")]
        lite_chain = [ModelConfig(model="a/lite", api_key="k")]

        with _saved(explicit_fallbacks=(saved_main, saved_lite), chains=(main_chain, lite_chain)):
            params = await make_bridge()._build_agent_params("hello")

        assert params is not None
        assert params.fallback_model_cfg == saved_main
        assert params.fallback_lite_model_cfg == saved_lite
        assert params.fallback_model_cfgs == main_chain
        assert params.fallback_lite_model_cfgs == lite_chain

    async def test_no_chain_leaves_the_fallbacks_empty(self) -> None:
        with _saved():
            params = await make_bridge()._build_agent_params("hello")

        assert params is not None
        assert params.fallback_model_cfg is None
        assert params.fallback_model_cfgs is None
        assert params.fallback_lite_model_cfg is None
        assert params.fallback_lite_model_cfgs is None


class TestMcpServers:
    async def test_the_profile_narrows_the_servers_and_the_tools_of_those_it_keeps(self) -> None:
        servers = [_mcp("docs"), _mcp("github")]
        profile = _profile(mcp_ids=("github",), mcp_tool_selections={"github": ("search",)})

        with _saved(profile=profile, mcp_servers=servers):
            params = await make_bridge()._build_agent_params("hello")

        assert params is not None
        assert params.mcp_cfg == [_mcp("github").model_copy(update={"tool_include": ["search"]})]

    async def test_every_saved_server_is_offered_when_no_profile_answers(self) -> None:
        servers = [_mcp("docs"), _mcp("github")]

        with _saved(mcp_servers=servers):
            params = await make_bridge()._build_agent_params("hello")

        assert params is not None
        assert params.mcp_cfg == servers


class TestInstructions:
    @pytest.mark.parametrize(
        ("instructions", "system_prompt", "expected"),
        [
            ("Be brief.", "You plan trips.", "Be brief.\n\nYou plan trips."),
            ("", "You plan trips.", "You plan trips."),
            ("Be brief.", None, "Be brief."),
            ("", None, ""),
        ],
    )
    async def test_the_profile_prompt_follows_the_users_and_the_voice_rules_come_last(
        self, instructions: str, system_prompt: str | None, expected: str
    ) -> None:
        with _saved(profile=_profile(system_prompt=system_prompt), instructions=instructions):
            params = await make_bridge()._build_agent_params("hello")

        assert params is not None
        assert params.user_instructions == expected + _VOICE_SYSTEM_SUFFIX


class TestTranscript:
    async def test_a_turn_without_history_asks_the_bare_question(self) -> None:
        with _saved():
            params = await make_bridge()._build_agent_params("what time is it")

        assert params is not None
        assert params.query == "what time is it"

    async def test_only_the_most_recent_exchanges_travel_with_the_question(self) -> None:
        bridge = make_bridge()
        total = _MAX_TRANSCRIPT_HISTORY + 2
        bridge._transcript = [
            _TranscriptEntry(role="user" if i % 2 == 0 else "assistant", text=f"line {i}") for i in range(total)
        ]

        with _saved():
            params = await bridge._build_agent_params("and tomorrow?")

        assert params is not None
        kept = [f"{'User' if i % 2 == 0 else 'Assistant'}: line {i}" for i in range(2, total)]
        assert params.query == "and tomorrow?\n\n[Recent voice transcript for context]\n" + "\n".join(kept)
