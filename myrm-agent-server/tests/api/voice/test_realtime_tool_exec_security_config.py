"""Realtime tool-exec: the saved security config reaches the agent the route builds for a tool call.

``/realtime-tool-exec`` builds a one-tool agent per call. An agent applies the policy its build was given once more when it
first runs, after the per-turn reload, so a build whose params carry no saved config judges that first run by the default
policy: the default countdown seconds, no saved YOLO choice and no saved command denylist. The route assembles real
``GeneralAgentParams``; only the settings store (a stand-in loader) and the stream service (it records the params it is
handed) are replaced.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.ai_agents.agent_params import GeneralAgentParams
from app.core.channel_bridge.config_loader import UserConfigs
from app.core.types import ModelConfig


def _voice_app() -> FastAPI:
    from app.api.voice.realtime import router

    app = FastAPI()
    app.include_router(router, prefix="/api/v1/voice")
    return app


@contextmanager
def _user_settings(saved: dict[str, object] | None) -> Iterator[None]:
    """The user's settings as the loader hands them out, ``saved`` being the security config in them.

    The agent profile resolver knows no profile for the agent, so the call runs with the default tool set.
    """
    configs = UserConfigs(
        model_cfg=ModelConfig(model="test/model", api_key="test-key"),
        search_cfg=None,
        search_is_user_configured=False,
        retrieval_dict=None,
        personal_settings_dict={},
        mcp_dict=None,
        security_config_dict=saved,
    )
    resolver = MagicMock()
    resolver.resolve = AsyncMock(return_value=None)
    with (
        patch("app.core.channel_bridge.config_loader.load_user_configs", new=AsyncMock(return_value=configs)),
        patch("app.services.agent.profile.profile_resolver.get_agent_profile_resolver", return_value=resolver),
    ):
        yield


async def _params_handed_to_the_agent(saved: dict[str, object] | None) -> GeneralAgentParams:
    """The params the route builds for one tool call, as the stream service receives them."""
    handed: list[GeneralAgentParams] = []

    async def record(params: GeneralAgentParams, **_: object) -> AsyncIterator[dict[str, object]]:
        handed.append(params)
        yield {"type": "message", "data": "tool-ok"}

    with (
        _user_settings(saved),
        patch("app.services.agent.streaming.ai_agent_service_stream", record),
        patch("app.services.agent.runtime_context.build_agent_runtime_context", AsyncMock(return_value={})),
        patch("app.services.agent.runtime_context.resolve_stream_execution_mode", return_value=None),
        # The event log would otherwise point at the user's data directory.
        patch("app.ai_agents.event_log_injector.inject_event_log_config"),
    ):
        async with AsyncClient(transport=ASGITransport(app=_voice_app()), base_url="http://test") as client:
            response = await client.post(
                "/api/v1/voice/realtime-tool-exec",
                json={"tool_name": "web_search", "arguments": {"query": "budget"}, "agent_id": "builtin-general"},
            )

    assert response.status_code == 200
    assert response.json()["result"] == "tool-ok"
    assert len(handed) == 1
    return handed[0]


@pytest.mark.asyncio
async def test_tool_exec_params_carry_the_saved_security_config() -> None:
    saved: dict[str, object] = {"yoloModeEnabled": True, "approvalTimeoutSeconds": 900, "commandDenylist": ["rm -rf /tmp/x"]}

    params = await _params_handed_to_the_agent(saved)

    assert params.security_config_raw == saved


@pytest.mark.asyncio
async def test_tool_exec_params_carry_no_security_config_when_nothing_is_saved() -> None:
    params = await _params_handed_to_the_agent(None)

    assert params.security_config_raw is None
