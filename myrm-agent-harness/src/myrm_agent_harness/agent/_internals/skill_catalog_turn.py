"""Per-turn delivery of the bound skills catalog and sync of the ``skill_search`` index.

[INPUT]
- agent._internals.turn_history::TurnHistory, read_thread_messages (POS: whether the turn rebuilds the conversation or extends the thread, and the thread a resume continues)
- agent._internals.agent_recovery::rebuild_agent_graph (POS: compiles the agent's graph again from its cached tools, which is how a tool that comes or goes reaches the model)
- agent.skills.runtime.skill_catalog_delivery (POS: baseline / update block rendering and thread inspection)
- agent.meta_tools.discover_capability.discover_capability_tool::sync_discover_capability_tool (POS: mounts or removes skill_search_tool)
- agent.skill_agent.context::set_bound_skills_receipt (POS: bound skills of the turn for turn-end metadata)

[OUTPUT]
- CatalogDelivery: what the turn delivered and whether the tool array changed
- deliver_bound_skills_catalog(): baseline on a rebuilt conversation, tail update on a continued thread
- sync_bound_skills_for_resume(): refresh the skill_search index before a HITL resume (messages untouched)

[POS]
Turn-prep seam between ``agent_runtime.run_agent_loop`` and the catalog delivery module. Two
fingerprints keep two concerns apart: the rendered catalog hash (read from the thread) decides
whether an update message is due, the bound-set fingerprint (kept on the agent) decides whether the
``skill_search`` index must be rebuilt. ``no_builtin_tools`` is the gate for both: the catalog sends the
model to the built-in ``skill_select_tool`` and ``skill_search_tool``, so an agent running with it gets neither
the catalog nor the index, even when a host tool shares one of those names; the turn receipt still lists its
bound skills.

The tool array of a continued thread only grows. Once a catalog block of the thread named skills left out of the
list, its routing rules sent the model to ``skill_search_tool``, so every later turn and resume keeps the tool even
when the bound set shrinks until everything is inline: a tool array that loses a tool invalidates the provider
cache of the whole prefix, while a kept tool costs a few hundred tokens. Its index still follows the bound set. A
rebuilt conversation (``append`` / ``replace``) starts a new prefix and decides afresh. The model is bound to the tools
its graph was compiled with, so a tool that comes or goes compiles the graph again.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from langchain_core.messages import HumanMessage

from myrm_agent_harness.agent._internals.agent_recovery import rebuild_agent_graph
from myrm_agent_harness.agent._internals.turn_history import read_thread_messages
from myrm_agent_harness.agent.skills.runtime.skill_catalog_delivery import (
    ensure_skill_catalog_in_messages,
    first_human_index,
    plan_catalog_update,
    prepend_catalog_update,
    render_bound_skills_catalog,
    strip_catalog_blocks_from_message,
    thread_announced_hidden_skills,
)
from myrm_agent_harness.utils.logger_utils import get_agent_logger

if TYPE_CHECKING:
    from langchain_core.messages import BaseMessage

    from myrm_agent_harness.agent._internals.turn_history import TurnHistory
    from myrm_agent_harness.agent.base_agent import BaseAgent
    from myrm_agent_harness.agent.skill_agent import SkillAgent
    from myrm_agent_harness.backends.skills.types import SkillMetadata

logger = get_agent_logger(__name__)

_SEARCH_TOOL = "skill_search_tool"

CatalogAction = Literal["none", "skipped", "baseline", "update", "unchanged"]


@dataclass(frozen=True, slots=True)
class CatalogDelivery:
    """Outcome of the catalog step of a turn.

    ``none``: the turn has no catalog step (no skill backend, no new message, or an agent running
    with ``no_builtin_tools``). ``skipped``: the bound skills could not be loaded, nothing was
    delivered and the thread's last-delivered catalog stands. ``tools_changed``: the tool array of a
    continued thread differs from the previous turn's, which invalidates the provider cache of the
    whole prefix; a bound-set drift can only add ``skill_search_tool``, never take it away.
    """

    action: CatalogAction
    tools_changed: bool = False

    def telemetry(self) -> dict[str, int | str]:
        facts: dict[str, int | str] = {"catalog_delivery": self.action}
        if self.tools_changed:
            facts["tools_signature_changes"] = 1
        return facts


def _skill_agent_with_backend(agent_state: BaseAgent) -> SkillAgent | None:
    from myrm_agent_harness.agent.skill_agent import SkillAgent

    if isinstance(agent_state, SkillAgent) and agent_state.skill_backend is not None:
        return agent_state
    return None


def _model_can_load_skills(skill_agent: SkillAgent) -> bool:
    """Whether the framework gives the model its skill-loading path: the catalog and the tools it names.

    The catalog sends the model to the built-in ``skill_select_tool`` and ``skill_search_tool``, which an agent
    running with ``no_builtin_tools`` does not get. The switch decides, not the tools the model is bound to: a
    host tool that shares one of those names does not bring the catalog back.
    """
    return not skill_agent.config.no_builtin_tools


def _bound_set_fingerprint(skills: list[SkillMetadata]) -> str:
    """Identity of everything the ``skill_search`` index and its mount decision are built from."""
    rows = sorted(
        "\x1f".join(
            (
                skill.name,
                skill.description,
                skill.storage_skill_id or "",
                str(skill.available),
                str(skill.model_invocable),
                str(skill.always),
            )
        )
        for skill in skills
    )
    return hashlib.sha256("\x1e".join(rows).encode("utf-8")).hexdigest()[:16]


def _search_tool_mounted(agent_state: SkillAgent) -> bool:
    """Whether the agent's tool set holds ``skill_search_tool``, which is what its compiled graph offers the model."""
    return any(tool.name == _SEARCH_TOOL for tool in agent_state._cached_tools or ())


def _sync_skill_search_index(agent_state: SkillAgent, bound_skills: list[SkillMetadata], *, retain: bool) -> bool:
    """Rebuild, mount or remove ``skill_search_tool`` when the bound set or ``retain`` changed; True when it is mounted.

    ``retain`` is part of what the index was synced for: a thread that was told about the tool keeps it.
    A tool that comes or goes reaches the model only through the compiled graph, which binds the tools it was
    compiled with, so the graph is compiled again then. A tool that stays gets its fresh index through the
    run's resolved tools, which the tool-execution lifecycle looks up by name.
    """
    synced_for = f"{_bound_set_fingerprint(bound_skills)}:{int(retain)}"
    registry = agent_state._tool_registry
    if synced_for == agent_state._synced_skill_fingerprint or registry is None:
        return _search_tool_mounted(agent_state)

    from myrm_agent_harness.agent._internals._agent_build import _weave_dynamic_schemas
    from myrm_agent_harness.agent.meta_tools.discover_capability.discover_capability_tool import (
        sync_discover_capability_tool,
    )
    from myrm_agent_harness.agent.middlewares._session_context import set_active_resolved_tools
    from myrm_agent_harness.agent.tool_management.tool_layers import (
        get_tool_layer,
        get_tool_registry_sort_key,
    )

    was_mounted = _search_tool_mounted(agent_state)
    sync_discover_capability_tool(
        registry,
        skills=bound_skills,
        skill_configs=getattr(agent_state, "skill_configs", None),
        available_tool_names=getattr(agent_state, "_available_tool_names", None),
        available_tool_groups=getattr(agent_state, "_available_tool_groups", None),
        locale=agent_state._prompt_locale(),
        retain=retain,
    )
    agent_state._cached_tools = _weave_dynamic_schemas(registry.resolve())
    agent_state._cached_tools.sort(key=lambda tool: get_tool_registry_sort_key(tool.name, get_tool_layer(tool.name)))
    set_active_resolved_tools(agent_state._cached_tools)
    agent_state._synced_skill_fingerprint = synced_for

    mounted = _search_tool_mounted(agent_state)
    if mounted != was_mounted and agent_state._agent is not None:
        rebuild_agent_graph(agent_state)
    logger.debug(
        "skill_search index synced (%d bound skills, retain=%s, mounted=%s)", len(bound_skills), retain, mounted
    )
    return mounted


def _deliver_update(
    messages: list[BaseMessage],
    agent_state: SkillAgent,
    bound_skills: list[SkillMetadata],
    history: TurnHistory,
) -> CatalogAction:
    """Prepend an update to the new HumanMessage when the thread's last-delivered catalog is out of date."""
    first_idx = first_human_index(messages)
    if first_idx is None:
        return "none"

    rendered = render_bound_skills_catalog(
        bound_skills,
        skill_configs=agent_state.skill_configs,
        available_tool_names=agent_state._available_tool_names,
        available_tool_groups=agent_state._available_tool_groups,
    )
    update_block = plan_catalog_update(history.thread_messages, rendered)
    new_message = messages[first_idx]
    assert isinstance(new_message, HumanMessage)
    if update_block is None:
        messages[first_idx] = strip_catalog_blocks_from_message(new_message)
        return "unchanged"
    messages[first_idx] = prepend_catalog_update(new_message, update_block)
    return "update"


async def deliver_bound_skills_catalog(
    messages: list[BaseMessage],
    agent_state: BaseAgent,
    history: TurnHistory,
) -> CatalogDelivery:
    """Deliver the bound skills catalog for a new-message turn.

    A rebuilt conversation (``append`` / ``replace``) gets the baseline on its first HumanMessage.
    A continued thread keeps the baseline it has and gets an update on the new HumanMessage when the
    rendered catalog drifted from what the thread last delivered. A failed skill load delivers
    nothing: the thread's last-delivered catalog stands and the next turn tries again. An agent
    running with ``no_builtin_tools`` is delivered nothing either.
    """
    skill_agent = _skill_agent_with_backend(agent_state)
    if skill_agent is None:
        return CatalogDelivery(action="none")

    from myrm_agent_harness.agent.skill_agent.context import set_bound_skills_receipt

    bound_skills = await skill_agent._load_bound_skills()
    if bound_skills is None:
        # An unknown bind list reports no bound skills rather than a stale one.
        set_bound_skills_receipt([])
        ensure_skill_catalog_in_messages(messages, [])
        return CatalogDelivery(action="skipped")

    set_bound_skills_receipt(bound_skills)
    if not _model_can_load_skills(skill_agent):
        return CatalogDelivery(action="none")

    # Only a continued thread has a warm prefix that a different tool array invalidates, and only it keeps the tool.
    continued = history.mode == "continue"
    announced = continued and thread_announced_hidden_skills(history.thread_messages)
    offered = _search_tool_mounted(skill_agent)
    # An agent that synced an earlier turn still holds that turn's tools; a freshly built one knows only what the
    # thread told the model.
    previous = offered if skill_agent._synced_skill_fingerprint is not None else announced
    mounted = _sync_skill_search_index(skill_agent, bound_skills, retain=continued and (announced or offered))

    if continued:
        return CatalogDelivery(
            action=_deliver_update(messages, skill_agent, bound_skills, history),
            tools_changed=mounted != previous,
        )

    ensure_skill_catalog_in_messages(
        messages,
        bound_skills,
        skill_configs=skill_agent.skill_configs,
        available_tool_names=skill_agent._available_tool_names,
        available_tool_groups=skill_agent._available_tool_groups,
    )
    return CatalogDelivery(action="baseline")


async def sync_bound_skills_for_resume(agent_state: BaseAgent, thread_id: str) -> None:
    """Refresh the bound-skills receipt and the ``skill_search`` index before a HITL resume.

    The thread's messages are left alone: a bind-list drift during the pause reaches the model
    as an update on the next new message. The resumed turn continues ``thread_id``, so a tool the thread
    was told about stays in its tool array. An agent running with ``no_builtin_tools`` has no index to refresh.
    """
    skill_agent = _skill_agent_with_backend(agent_state)
    if skill_agent is None:
        return
    from myrm_agent_harness.agent.skill_agent.context import set_bound_skills_receipt

    bound_skills = await skill_agent._load_bound_skills()
    if bound_skills is None:
        set_bound_skills_receipt([])
        return

    set_bound_skills_receipt(bound_skills)
    if _model_can_load_skills(skill_agent):
        # The thread is read only when the agent does not offer the tool already.
        retain = _search_tool_mounted(skill_agent) or thread_announced_hidden_skills(
            await read_thread_messages(skill_agent.checkpointer, thread_id)
        )
        _sync_skill_search_index(skill_agent, bound_skills, retain=retain)


__all__ = [
    "CatalogDelivery",
    "deliver_bound_skills_catalog",
    "sync_bound_skills_for_resume",
]
