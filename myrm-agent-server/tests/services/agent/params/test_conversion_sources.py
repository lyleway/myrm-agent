"""External data-source resolution of an agent turn: the search service, the embedding model and the MCP servers.

[INPUT]
app.services.agent.params.conversion.sources (POS: assembles what the agent reads from outside, from the request and the saved configuration)
app.core.channel_bridge.config_loader::UserConfigs (POS: decrypted saved configuration bundle, a duck-typed stand-in here)

[OUTPUT]
That a cached search service is used as is while a missing one triggers exactly one cache bypass whose refreshed bundle then
supplies every source, that the request's retrieval override beats the saved embedding setting, that request MCP servers beat
saved ones, and that no configuration means no embedding and no MCP servers.

[POS]
Unit tests; the whole conversion (including these sources) runs end to end in ``test_converter_web_search_mount.py``.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

from app.core.channel_bridge.config_loader import UserConfigs
from app.services.agent.params.conversion.sources import resolve_config_sources
from app.services.agent.params.models import AgentRequest

_INVALIDATE = "app.core.channel_bridge.config_cache.invalidate_user_configs_cache"
_RELOAD = "app.core.channel_bridge.config_loader.load_user_configs"


def _retrieval(model: str, key: str) -> dict[str, object]:
    return {"embeddingApplied": True, "embeddingConfig": {"provider": "openai", "model": model, "apiKey": key}}


def _saved_mcp(name: str) -> dict[str, object]:
    return {"mcpConfigs": [{"name": name, "type": "stdio", "command": "npx", "enabled": True}]}


def _configs(**fields: object) -> UserConfigs:
    defaults: dict[str, object] = {
        "search_cfg": object(),
        "search_is_user_configured": True,
        "retrieval_dict": {},
        "mcp_dict": {},
        "org_mcp_dict": {},
    }
    defaults.update(fields)
    return cast(UserConfigs, SimpleNamespace(**defaults))


def _request(**fields: object) -> AgentRequest:
    return AgentRequest.model_validate({"message_id": "msg-sources", **fields})


async def test_a_cached_search_service_is_used_without_reloading_the_configuration() -> None:
    configs = _configs()

    with patch(_INVALIDATE) as invalidate, patch(_RELOAD, AsyncMock()) as reload:
        sources = await resolve_config_sources(_request(), configs)

    assert sources.search_cfg is configs.search_cfg
    assert sources.search_is_user_configured is True
    invalidate.assert_not_called()
    reload.assert_not_awaited()


async def test_a_missing_search_service_bypasses_the_cache_once_and_the_refreshed_bundle_supplies_every_source() -> None:
    stale = _configs(search_cfg=None, search_is_user_configured=False)
    refreshed = _configs(retrieval_dict=_retrieval("text-embedding-3-small", "sk-refreshed"), mcp_dict=_saved_mcp("files"))

    with patch(_INVALIDATE) as invalidate, patch(_RELOAD, AsyncMock(return_value=refreshed)) as reload:
        sources = await resolve_config_sources(_request(), stale)

    invalidate.assert_called_once_with()
    reload.assert_awaited_once_with()
    assert sources.search_cfg is refreshed.search_cfg
    assert sources.search_is_user_configured is True
    assert sources.embedding_cfg is not None and sources.embedding_cfg.api_key == "sk-refreshed"
    assert [server.name for server in sources.mcp_configs or []] == ["files"]


async def test_a_refresh_that_still_has_no_search_service_leaves_the_original_bundle_in_charge() -> None:
    stale = _configs(search_cfg=None, search_is_user_configured=False, retrieval_dict=_retrieval("m", "sk-stale"))
    refreshed = _configs(search_cfg=None, retrieval_dict=_retrieval("m", "sk-refreshed"))

    with patch(_INVALIDATE), patch(_RELOAD, AsyncMock(return_value=refreshed)):
        sources = await resolve_config_sources(_request(), stale)

    assert sources.search_cfg is None
    assert sources.embedding_cfg is not None and sources.embedding_cfg.api_key == "sk-stale"


async def test_the_request_retrieval_override_beats_the_saved_embedding_setting() -> None:
    configs = _configs(retrieval_dict=_retrieval("text-embedding-3-small", "sk-saved"))
    request = _request(retrieval_dict=_retrieval("text-embedding-3-large", "sk-request"))

    sources = await resolve_config_sources(request, configs)

    assert sources.embedding_cfg is not None
    assert sources.embedding_cfg.api_key == "sk-request"
    assert sources.embedding_cfg.model.endswith("text-embedding-3-large")


async def test_the_saved_embedding_setting_is_used_when_the_request_names_none() -> None:
    configs = _configs(retrieval_dict=_retrieval("text-embedding-3-small", "sk-saved"))

    sources = await resolve_config_sources(_request(), configs)

    assert sources.embedding_cfg is not None and sources.embedding_cfg.api_key == "sk-saved"


async def test_request_mcp_servers_are_validated_and_beat_the_saved_ones() -> None:
    configs = _configs(mcp_dict=_saved_mcp("saved"))
    request = _request(mcp_cfg=[{"name": "from-request", "type": "stdio", "command": "echo"}])

    sources = await resolve_config_sources(request, configs)

    assert [server.name for server in sources.mcp_configs or []] == ["from-request"]


async def test_saved_mcp_servers_are_used_when_the_request_names_none_and_org_servers_are_appended() -> None:
    configs = _configs(
        mcp_dict=_saved_mcp("saved"),
        org_mcp_dict={"servers": [{"name": "org-tools", "type": "stdio", "command": "org-mcp"}]},
    )

    sources = await resolve_config_sources(_request(), configs)

    assert [server.name for server in sources.mcp_configs or []] == ["saved", "org-tools"]


async def test_no_configuration_means_no_embedding_no_mcp_servers_and_no_user_search_service() -> None:
    with patch(_INVALIDATE) as invalidate, patch(_RELOAD, MagicMock()) as reload:
        sources = await resolve_config_sources(_request(), None)

    assert (sources.search_cfg, sources.embedding_cfg, sources.mcp_configs) == (None, None, None)
    assert sources.search_is_user_configured is False
    invalidate.assert_not_called()
    reload.assert_not_called()
