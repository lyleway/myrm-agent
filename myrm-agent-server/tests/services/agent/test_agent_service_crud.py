"""Tests for AgentService listing, id/name resolution, field persistence and the delete cascades."""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.database.dto import (
    AgentCreate,
    AgentMemoryPolicyConfig,
    AgentSessionPolicyConfig,
    AgentUpdate,
    CommandBindingConfig,
    ModelSelection,
    SkillConfig,
    ToolGatewayConfigDTO,
)
from app.database.models import CronJobModel
from app.services.agent.agent_service import AgentService
from app.services.agent.profile.profile_snapshot_service import ProfileSnapshotService
from app.services.event.app_event_bus import AppEventType

_BUS = "app.services.agent.agent_service.get_event_bus"
_SKILL_STORE = "myrm_agent_harness.agent.skills.evolution.db.store.SkillStore"
_TOPIC_MANAGER = "app.core.channel_bridge.topic_config.SqlTopicManager"
_KANBAN_INSTANCE = "app.services.kanban.KanbanService.get_instance"
_SKILL_CONFIG_VALIDATION = "app.services.agent.skill_instance_resolver.validate_agent_skill_config_instances"
_REPO_UPDATE = "app.database.repositories.uow.BoundAgentRepository.update_profile"


@pytest.fixture(autouse=True)
def command_reload(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Stop the background command-binding reload that every agent mutation schedules.

    The task reads the fixture's single in-memory connection; its connection reset would roll back the next write
    of the test mid-flush.
    """
    reload_mock = MagicMock()
    monkeypatch.setattr("app.services.agent.profile.profile_mutation._reload_command_bindings", reload_mock)
    return reload_mock


async def _create_agent(name: str = "Agent") -> str:
    return (await AgentService.create_agent(AgentCreate(name=name, description="created"))).id


@pytest.mark.asyncio
async def test_get_agent_list_paginates_and_excludes_hidden_builtins(
    test_db: sessionmaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = [await _create_agent(f"Agent {i}") for i in range(3)]
    monkeypatch.setattr("app.services.features.product_surface.HIDDEN_BUILTIN_AGENT_IDS", frozenset({ids[0]}))

    first_page, total = await AgentService.get_agent_list(page=1, page_size=1)
    second_page, second_total = await AgentService.get_agent_list(page=2, page_size=1)
    past_the_end, _ = await AgentService.get_agent_list(page=3, page_size=1)

    assert total == second_total == 2
    assert len(first_page) == len(second_page) == 1
    assert {p.id for p in first_page + second_page} == set(ids[1:])
    assert past_the_end == []


@pytest.mark.asyncio
async def test_resolve_agent_prefers_id_then_falls_back_to_name(test_db: sessionmaker) -> None:
    agent_id = await _create_agent("Research Bot")

    by_id = await AgentService.resolve_agent(agent_id)
    by_name = await AgentService.resolve_agent("  research bot ")
    by_name_only = await AgentService.get_agent_by_name("RESEARCH BOT")

    assert by_id is not None and by_id.id == agent_id
    assert by_name is not None and by_name.id == agent_id
    assert by_name_only is not None and by_name_only.id == agent_id
    assert await AgentService.resolve_agent("no-such-agent") is None
    assert await AgentService.get_agent_by_name("   ") is None


@pytest.mark.asyncio
async def test_create_agent_persists_model_selection(test_db: sessionmaker) -> None:
    selection = ModelSelection(providerId="openai", model="gpt-4o", modelKwargs={"temperature": 0.2})

    created = await AgentService.create_agent(AgentCreate(name="Pinned", description="d", model_selection=selection))

    stored = await AgentService.get_agent_by_id(created.id)
    assert created.model == "gpt-4o"
    assert stored is not None
    assert stored.metadata["model_selection_full"] == selection.model_dump(by_alias=True, exclude_none=True)


@pytest.mark.asyncio
async def test_busy_input_mode_persists_across_unrelated_updates_and_clears_on_explicit_null(
    test_db: sessionmaker,
) -> None:
    created = await AgentService.create_agent(AgentCreate(name="Queued", description="d", busy_input_mode="queue"))

    async def stored_mode() -> object:
        stored = await AgentService.get_agent_by_id(created.id)
        assert stored is not None
        return stored.metadata["busy_input_mode"]

    assert await stored_mode() == "queue"

    await AgentService.update_agent(created.id, AgentUpdate(description="renamed"))
    assert await stored_mode() == "queue"

    await AgentService.update_agent(created.id, AgentUpdate(busy_input_mode="steer"))
    assert await stored_mode() == "steer"

    await AgentService.update_agent(created.id, AgentUpdate(busy_input_mode=None))
    assert await stored_mode() is None


@pytest.mark.asyncio
async def test_update_agent_persists_every_supplied_field(test_db: sessionmaker) -> None:
    agent_id = await _create_agent("Before")
    selection = ModelSelection(providerId="openai", model="gpt-4o")
    update = AgentUpdate(
        name="After",
        description="after",
        avatar_url="https://example.com/a.png",
        model_selection=selection,
        skill_ids=["skill-a"],
        skill_configs={"skill-a": SkillConfig(is_core=True)},
        enabled_builtin_tools=["web_search"],
        system_prompt="Be brief.",
        max_iterations=42,
        memory_policy=AgentMemoryPolicyConfig(allow_l3_extraction=False),
        workspace_policy="READ_ONLY_SANDBOX",
        mcp_ids=["mcp-1"],
        mcp_tool_selections={"mcp-1": ["tool_a"]},
        home_directory="/tmp/agent-home",
        security_overrides={"sandbox": True},
        default_security_preset="explore",
        allow_discovery=False,
        subagent_ids=["helper-1"],
        engine_params={"max_tool_calls": 7},
        is_pareto_preset=True,
        cost_reduction_ratio=0.7,
        auto_restore_domains=["example.com"],
        suggestion_prompts=["Summarize this"],
        openapi_services=[{"name": "billing"}],
        agent_type="team",
        session_policy=AgentSessionPolicyConfig(mode="idle", idle_minutes=30),
        notify_targets=[{"channel": "slack", "recipient_id": "U1"}],
        tool_gateway_config=ToolGatewayConfigDTO(use_gateway=True, gateway_url="https://gateway.example.com"),
        browser_source="launch",
        dialog_policy="auto_accept",
        session_recording="always",
        busy_input_mode="queue",
        cron_post_run_verify=True,
        command_bindings=[CommandBindingConfig(command_name="daily", skill_ids=["skill-a"])],
    )

    with patch(_BUS, return_value=MagicMock()), patch(_SKILL_CONFIG_VALIDATION, new=AsyncMock()):
        outcome = await AgentService.update_agent(agent_id, update)

    stored = await AgentService.get_agent_by_id(agent_id)
    assert outcome is not None and stored is not None
    assert (stored.display_name, stored.description, stored.avatar) == ("After", "after", "https://example.com/a.png")
    assert stored.model == "gpt-4o"
    assert stored.skills == ["skill-a"]
    assert stored.skill_configs == {"skill-a": {"is_core": True, "instance_name": None}}
    assert stored.tools_allowed == ["web_search"]
    assert (stored.system_prompt, stored.max_iterations) == ("Be brief.", 42)
    assert stored.memory_policy is not None and stored.memory_policy.allow_l3_extraction is False
    assert stored.command_bindings is not None
    assert [(b.command_name, b.skill_ids) for b in stored.command_bindings] == [("daily", ("skill-a",))]
    meta = stored.metadata
    assert meta["model_selection_full"] == selection.model_dump(by_alias=True, exclude_none=True)
    assert meta["workspace_policy"] == "READ_ONLY_SANDBOX"
    assert meta["mcp_ids"] == ["mcp-1"]
    assert meta["mcp_tool_selections"] == {"mcp-1": ["tool_a"]}
    assert meta["home_directory"] == "/tmp/agent-home"
    assert meta["security_overrides"] == {"sandbox": True}
    assert meta["default_security_preset"] == "explore"
    assert meta["allow_discovery"] is False
    assert meta["subagent_ids"] == ["helper-1"]
    assert meta["engine_params"] == {"max_tool_calls": 7, "is_pareto_preset": True, "cost_reduction_ratio": 0.7}
    assert meta["auto_restore_domains"] == ["example.com"]
    assert meta["suggestion_prompts"] == ["Summarize this"]
    assert meta["openapi_services"] == [{"name": "billing"}]
    assert meta["agent_type"] == "team"
    assert meta["session_policy"] == {"mode": "idle", "daily_reset_hour": 4, "idle_minutes": 30}
    assert meta["notify_targets"] == [{"channel": "slack", "recipient_id": "U1"}]
    assert meta["tool_gateway_config"]["gateway_url"] == "https://gateway.example.com"
    assert (meta["browser_source"], meta["dialog_policy"], meta["session_recording"], meta["busy_input_mode"]) == (
        "launch",
        "auto_accept",
        "always",
        "queue",
    )
    assert meta["cron_post_run_verify"] is True


@pytest.mark.asyncio
async def test_update_agent_reports_snapshot_failure_but_still_updates(test_db: sessionmaker) -> None:
    agent_id = await _create_agent()
    failing_snapshot = AsyncMock(side_effect=RuntimeError("snapshot store down"))

    with patch.object(ProfileSnapshotService, "save_profile_snapshot", new=failing_snapshot):
        outcome = await AgentService.update_agent(agent_id, AgentUpdate(description="changed"))

    assert outcome is not None
    assert outcome.snapshot_saved is False
    assert outcome.profile.description == "changed"
    failing_snapshot.assert_awaited_once()


@pytest.mark.asyncio
async def test_update_agent_returns_none_when_the_row_vanishes_before_the_write(test_db: sessionmaker) -> None:
    agent_id = await _create_agent()

    with patch(_REPO_UPDATE, new=AsyncMock(return_value=None)):
        outcome = await AgentService.update_agent(agent_id, AgentUpdate(description="changed"))

    assert outcome is None


@pytest.mark.asyncio
async def test_update_agent_returns_none_for_an_unknown_id(test_db: sessionmaker) -> None:
    assert await AgentService.update_agent("no-such-agent", AgentUpdate(description="changed")) is None


@pytest.mark.asyncio
async def test_built_in_flag_cannot_be_lifted_and_protects_the_agent_from_deletion(test_db: sessionmaker) -> None:
    agent_id = await _create_agent("Core")

    await AgentService.update_agent(agent_id, AgentUpdate(is_built_in=True))
    flagged = await AgentService.get_agent_by_id(agent_id)
    await AgentService.update_agent(agent_id, AgentUpdate(is_built_in=False))
    still_flagged = await AgentService.get_agent_by_id(agent_id)

    assert flagged is not None and flagged.built_in is True
    assert still_flagged is not None and still_flagged.built_in is True
    with pytest.raises(PermissionError, match="cannot be deleted"):
        await AgentService.delete_agent(agent_id)
    assert await AgentService.get_agent_by_id(agent_id) is not None


@pytest.mark.asyncio
async def test_update_agent_survives_rebind_event_publish_failure(test_db: sessionmaker) -> None:
    agent_id = await _create_agent()
    bus = MagicMock()
    bus.publish.side_effect = RuntimeError("event bus down")

    with patch(_BUS, return_value=bus):
        outcome = await AgentService.update_agent(agent_id, AgentUpdate(subagent_ids=["helper-1"]))

    assert outcome is not None
    assert outcome.profile.metadata["subagent_ids"] == ["helper-1"]
    published = bus.publish.call_args.args[0]
    assert published.event_type == AppEventType.SUBAGENT_REBIND_REQUIRED


@pytest.mark.asyncio
async def test_delete_agent_cascades_to_skills_bindings_kanban_and_cron(test_db: sessionmaker, command_reload: MagicMock) -> None:
    agent_id = await _create_agent("Doomed")
    async with test_db() as session:
        for job_id, owner in (("job-1", agent_id), ("job-2", "another-agent")):
            session.add(CronJobModel(id=job_id, name=job_id, job_type="agent", schedule={"kind": "interval"}, agent_id=owner))
        await session.commit()
    skill_store = MagicMock()
    skill_store.delete_skills_by_agent = AsyncMock(return_value=2)
    topic_manager = MagicMock()
    topic_manager.remove_agent_from_all_bindings = AsyncMock()
    kanban = MagicMock()
    kanban.clear_agent_references = AsyncMock(return_value=3)

    with (
        patch(_SKILL_STORE, return_value=skill_store),
        patch(_TOPIC_MANAGER, return_value=topic_manager),
        patch(_KANBAN_INSTANCE, return_value=kanban),
    ):
        deleted = await AgentService.delete_agent(agent_id)

    assert deleted is True
    skill_store.delete_skills_by_agent.assert_awaited_once_with(agent_id)
    skill_store.close.assert_called_once_with()
    topic_manager.remove_agent_from_all_bindings.assert_awaited_once_with(agent_id)
    kanban.clear_agent_references.assert_awaited_once_with(agent_id)
    async with test_db() as session:
        owners = {row.id: row.agent_id for row in (await session.execute(select(CronJobModel))).scalars()}
    assert owners == {"job-1": None, "job-2": "another-agent"}
    assert await AgentService.get_agent_by_id(agent_id) is None
    assert command_reload.call_count == 2  # created, then deleted


@pytest.mark.asyncio
async def test_delete_agent_logs_each_failed_cascade_and_still_deletes(
    test_db: sessionmaker, caplog: pytest.LogCaptureFixture
) -> None:
    agent_id = await _create_agent("Doomed")

    with (
        caplog.at_level(logging.ERROR, logger="app.services.agent.agent_service"),
        patch(_SKILL_STORE, side_effect=RuntimeError("skills down")),
        patch(_TOPIC_MANAGER, side_effect=RuntimeError("bindings down")),
        patch(_KANBAN_INSTANCE, side_effect=RuntimeError("kanban down")),
        patch("app.database.connection.get_session", side_effect=RuntimeError("cron down")),
    ):
        deleted = await AgentService.delete_agent(agent_id)

    assert deleted is True
    assert await AgentService.get_agent_by_id(agent_id) is None
    failures = [record.getMessage() for record in caplog.records if record.levelno == logging.ERROR]
    assert len(failures) == 4
    for cause in ("skills down", "bindings down", "kanban down", "cron down"):
        assert any(cause in message for message in failures), cause


@pytest.mark.asyncio
async def test_delete_agent_returns_false_for_unknown_id(test_db: sessionmaker) -> None:
    assert await AgentService.delete_agent("no-such-agent") is False
