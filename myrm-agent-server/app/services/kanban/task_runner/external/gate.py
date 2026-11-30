"""Whether the security policy lets a task go to an external agent.

[INPUT]
- myrm_agent_harness.agent.security.channel_presets::build_channel_security_config (POS: the effective policy of a channel)
- app.core.security.session_overlay::SecurityOverlaySpec (POS: the overlays a request lays over the saved security config)
- app.services.external_agents.delegation::Denial, direct_turn_denial (POS: the security gate of a turn addressed to one external agent)
- task_runner.agent_run::KANBAN_CHANNEL (POS: the channel every kanban run is attributed to)

[OUTPUT]
- policy_denial: why the saved policy does not let a task go to the agent, or ``None`` when it may

[POS]
Judges the task the way the chat judges a turn addressed to one agent (the same tool, the same engine, the same saved
policy), under the policy of the kanban channel. The run is not under the worker's forced approval-free mode: that
mode exists so a Myrm worker never stops on an approval, and the external agent's own requests are decided one by one
by the person, not waved through. Only a deny stops the task: naming the agent on the task is the user's own go-ahead.
"""

from __future__ import annotations

from myrm_agent_harness.agent.security.channel_presets import build_channel_security_config

from app.config.deploy_mode import is_local_mode
from app.core.security.session_overlay import SecurityOverlaySpec
from app.services.external_agents.delegation import Denial, direct_turn_denial
from app.services.kanban.task_runner.agent_run import KANBAN_CHANNEL


def policy_denial(agent: str, saved_security: dict[str, object] | None) -> Denial | None:
    return direct_turn_denial(
        agent,
        SecurityOverlaySpec(),
        lambda overlay: build_channel_security_config(KANBAN_CHANNEL, overlay.apply(saved_security), local_mode=is_local_mode()),
    )
