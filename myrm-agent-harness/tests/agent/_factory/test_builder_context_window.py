"""The window the builder hands the external routing: the spec's own, else the one the model itself states."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.agent._factory.builder import create_skill_agent
from myrm_agent_harness.agent._factory.external_tools import ExternalTools
from myrm_agent_harness.agent.types import AgentRuntimeSpec


def _model(window: int | None) -> MagicMock:
    model = MagicMock()
    model.n_ctx = window
    model.model_name = None
    return model


async def _window_the_routing_got(*, spec_window: int | None, model_window: int | None) -> int | None:
    spec = AgentRuntimeSpec(agent_id="agent", name="agent", system_prompt="test", max_context_tokens=spec_window)
    routing = AsyncMock(return_value=ExternalTools(direct_tools=[], skills=[]))
    with (
        patch("myrm_agent_harness.agent._factory.builder.route_external_tools", routing),
        patch("myrm_agent_harness.agent.skill_agent.SkillAgent"),
    ):
        await create_skill_agent(spec=spec, llm=_model(model_window), executor=MagicMock())
    routing.assert_awaited_once()
    assert routing.await_args is not None
    window: int | None = routing.await_args.kwargs["context_window"]
    return window


class TestTheWindowTheRoutingGets:
    @pytest.mark.parametrize("model_window", [None, 8_192, 200_000])
    async def test_the_window_of_the_spec_wins_over_what_the_model_states(self, model_window: int | None):
        assert await _window_the_routing_got(spec_window=32_768, model_window=model_window) == 32_768

    async def test_without_a_window_in_the_spec_the_model_states_its_own(self):
        assert await _window_the_routing_got(spec_window=None, model_window=8_192) == 8_192

    async def test_a_window_nobody_knows_is_not_guessed(self):
        assert await _window_the_routing_got(spec_window=None, model_window=None) is None
