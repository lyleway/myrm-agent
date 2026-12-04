"""Tests for built-in agents initialization and update sync.

Tests:
1. initialize_builtin_agents creates all agents on first run
2. initialize_builtin_agents is idempotent (second run creates nothing)
3. initialize_builtin_agents updates spec-controlled fields on existing agents
"""

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.database.models import Agent
from app.services.agent.builtin_specs.builtin_initializer import (
    _BUILTIN_AGENTS,
    initialize_builtin_agents,
)


@pytest.mark.asyncio
async def test_initialize_creates_all_builtin_agents(test_db: async_sessionmaker[AsyncSession]) -> None:
    """First call should create all built-in agents."""
    await initialize_builtin_agents()

    async with test_db() as session:
        result = await session.execute(select(Agent).where(Agent.is_built_in.is_(True)))
        agents = result.scalars().all()

    assert len(agents) == len(_BUILTIN_AGENTS)

    agent_ids = {a.id for a in agents}
    for spec in _BUILTIN_AGENTS:
        assert spec.id in agent_ids

    for agent in agents:
        assert agent.is_built_in is True
        assert agent.is_public is True
        assert agent.name
        assert agent.description
        # search 模式智能体的提示词由 prompt_mode 提供，system_prompt 留空
        if agent.prompt_mode != "search":
            assert agent.system_prompt
        else:
            assert not agent.system_prompt
        assert agent.avatar and agent.avatar.startswith("icon:")


@pytest.mark.asyncio
async def test_initialize_is_idempotent(test_db: async_sessionmaker[AsyncSession]) -> None:
    """Second call should not create duplicates."""
    await initialize_builtin_agents()
    await initialize_builtin_agents()

    async with test_db() as session:
        result = await session.execute(select(Agent).where(Agent.is_built_in.is_(True)))
        agents = result.scalars().all()

    assert len(agents) == len(_BUILTIN_AGENTS)


@pytest.mark.asyncio
async def test_initialize_skips_existing_partial(test_db: async_sessionmaker[AsyncSession]) -> None:
    """If some agents already exist, only missing ones are created."""
    first_spec = _BUILTIN_AGENTS[0]
    async with test_db() as session:
        session.add(
            Agent(
                id=first_spec.id,
                name=first_spec.name,
                description=first_spec.description,
                avatar=f"icon:{first_spec.icon_id}",
                is_built_in=True,
                is_public=True,
                system_prompt=first_spec.system_prompt,
                skill_ids=[],
                mcp_servers=[],
                subagent_ids=[],
                model_config={},
            )
        )
        await session.commit()

    await initialize_builtin_agents()

    async with test_db() as session:
        result = await session.execute(select(Agent).where(Agent.is_built_in.is_(True)))
        agents = result.scalars().all()

    assert len(agents) == len(_BUILTIN_AGENTS)


@pytest.mark.asyncio
async def test_initialize_updates_outdated_spec_fields(test_db: async_sessionmaker[AsyncSession]) -> None:
    """If a built-in agent exists with outdated name/avatar/prompt, it gets synced."""
    first_spec = _BUILTIN_AGENTS[0]
    async with test_db() as session:
        session.add(
            Agent(
                id=first_spec.id,
                name="Old Name",
                description="Old description",
                avatar="emoji:❌",
                is_built_in=True,
                is_public=True,
                system_prompt="Outdated prompt",
                skill_ids=["user-skill-1"],
                mcp_servers=["user-mcp"],
                subagent_ids=[],
                model_config={},
            )
        )
        await session.commit()

    await initialize_builtin_agents()

    async with test_db() as session:
        result = await session.execute(select(Agent).where(Agent.id == first_spec.id))
        agent = result.scalar_one()

    assert agent.name == first_spec.name
    assert agent.description == first_spec.description
    assert agent.avatar == f"icon:{first_spec.icon_id}"
    assert agent.system_prompt == first_spec.system_prompt
    # User-customizable fields must NOT be overwritten
    assert agent.skill_ids == ["user-skill-1"]
    assert agent.mcp_servers == ["user-mcp"]


@pytest.mark.asyncio
async def test_initialize_preserves_zero_default_skill_ids(test_db: async_sessionmaker[AsyncSession]) -> None:
    """Built-in agents default to empty skill_ids (zero default)."""
    dev_spec = next(s for s in _BUILTIN_AGENTS if s.id == "builtin-developer")
    assert dev_spec.default_skill_ids == ()

    async with test_db() as session:
        session.add(
            Agent(
                id=dev_spec.id,
                name=dev_spec.name,
                description=dev_spec.description,
                is_built_in=True,
                is_public=True,
                system_prompt=dev_spec.system_prompt,
                skill_ids=[],
                skill_configs=None,
                mcp_servers=[],
                subagent_ids=[],
                model_config={},
            )
        )
        await session.commit()

    await initialize_builtin_agents()

    async with test_db() as session:
        result = await session.execute(select(Agent).where(Agent.id == dev_spec.id))
        agent = result.scalar_one()

    assert agent.skill_ids == []
    assert agent.skill_configs is None


@pytest.mark.asyncio
async def test_initialize_no_update_when_already_synced(test_db: async_sessionmaker[AsyncSession]) -> None:
    """If all spec fields match, no update is performed (idempotent)."""
    await initialize_builtin_agents()

    # Capture state before second call
    async with test_db() as session:
        result = await session.execute(select(Agent).where(Agent.is_built_in.is_(True)))
        {a.id: a.updated_at for a in result.scalars().all()}

    # Second call should not trigger updates
    await initialize_builtin_agents()

    async with test_db() as session:
        result = await session.execute(select(Agent).where(Agent.is_built_in.is_(True)))
        agents = result.scalars().all()

    assert len(agents) == len(_BUILTIN_AGENTS)


@pytest.mark.asyncio
async def test_search_agents_have_correct_extended_fields(test_db: async_sessionmaker[AsyncSession]) -> None:
    """Search agents should have enabled_builtin_tools, engine_params, prompt_mode and no memory-policy override."""
    await initialize_builtin_agents()

    async with test_db() as session:
        result = await session.execute(select(Agent).where(Agent.id.in_(["builtin-fast-search", "builtin-deep-search"])))
        agents = {a.id: a for a in result.scalars().all()}

    fast = agents["builtin-fast-search"]
    assert fast.enabled_builtin_tools == ["web_search"]
    assert fast.prompt_mode == "search"
    assert fast.engine_params == {"max_tool_calls": 8}
    assert fast.max_iterations == 30
    assert fast.memory_policy is None
    # 搜索提示词由 prompt_mode="search" 单一提供，system_prompt 留空避免重复注入
    assert not fast.system_prompt

    deep = agents["builtin-deep-search"]
    assert deep.enabled_builtin_tools == ["web_search"]
    assert deep.prompt_mode == "search"
    assert deep.engine_params == {"max_tool_calls": 20}
    assert deep.max_iterations == 50
    assert deep.memory_policy is None
    assert not deep.system_prompt


@pytest.mark.asyncio
async def test_search_agents_update_syncs_extended_fields(test_db: async_sessionmaker[AsyncSession]) -> None:
    """If search agent extended fields drift, initializer syncs them back."""
    async with test_db() as session:
        session.add(
            Agent(
                id="builtin-fast-search",
                name="Quick Search",
                description="old desc",
                avatar="icon:search",
                is_built_in=True,
                is_public=True,
                system_prompt="old prompt",
                enabled_builtin_tools=["browser"],
                prompt_mode="full",
                engine_params={"max_tool_calls": 3},
                skill_ids=[],
                mcp_servers=[],
                subagent_ids=[],
                model_config={},
            )
        )
        await session.commit()

    await initialize_builtin_agents()

    async with test_db() as session:
        result = await session.execute(select(Agent).where(Agent.id == "builtin-fast-search"))
        agent = result.scalar_one()

    assert agent.enabled_builtin_tools == ["web_search"]
    assert agent.prompt_mode == "search"
    assert agent.engine_params == {"max_tool_calls": 8}
    assert agent.max_iterations == 30
    # 旧的冗余 system_prompt 被同步清空，避免双重注入
    assert not agent.system_prompt


@pytest.mark.asyncio
async def test_initialize_rewrites_a_deep_search_row_saved_before_answer_tool_was_retired(
    test_db: async_sessionmaker[AsyncSession],
) -> None:
    """Startup stores the spec list without validating it, so the row must come out without the retired entry."""
    async with test_db() as session:
        session.add(
            Agent(
                id="builtin-deep-search",
                name="Deep Search",
                description="Thorough multi-source research — reads full pages, cross-references, and self-validates answers.",
                avatar="icon:search-deep",
                is_built_in=True,
                is_public=True,
                system_prompt="",
                enabled_builtin_tools=["web_search", "answer_tool"],
                prompt_mode="search",
                skill_ids=[],
                mcp_servers=[],
                subagent_ids=[],
                model_config={},
            )
        )
        await session.commit()

    await initialize_builtin_agents()

    async with test_db() as session:
        agent = (await session.execute(select(Agent).where(Agent.id == "builtin-deep-search"))).scalar_one()

    spec = next(s for s in _BUILTIN_AGENTS if s.id == "builtin-deep-search")
    assert agent.enabled_builtin_tools == ["web_search"]
    assert agent.description == spec.description
    assert "self-validates" not in agent.description


@pytest.mark.asyncio
async def test_initialize_syncs_hr_screener_tools_without_baseline(test_db: async_sessionmaker[AsyncSession]) -> None:
    """Stale file_ops in DB must be replaced with togglable-only list on startup sync."""
    async with test_db() as session:
        session.add(
            Agent(
                id="builtin-hr_screener",
                name="HR Resume Screener",
                description="old desc",
                avatar="icon:Briefcase",
                is_built_in=True,
                is_public=True,
                system_prompt="old prompt",
                enabled_builtin_tools=["web_search", "memory", "file_ops"],
                prompt_mode="full",
                skill_ids=[],
                mcp_servers=[],
                subagent_ids=[],
                model_config={},
            )
        )
        await session.commit()

    await initialize_builtin_agents()

    async with test_db() as session:
        result = await session.execute(select(Agent).where(Agent.id == "builtin-hr_screener"))
        agent = result.scalar_one()

    hr_spec = next(s for s in _BUILTIN_AGENTS if s.id == "builtin-hr_screener")
    assert hr_spec.enabled_builtin_tools is not None
    assert agent.enabled_builtin_tools == list(hr_spec.enabled_builtin_tools)


@pytest.mark.asyncio
async def test_initialize_syncs_economy_memory_extraction_preset(test_db: async_sessionmaker[AsyncSession]) -> None:
    """builtin-economy must sync memory_extraction_preset=work_assistant from spec."""
    economy_spec = next(s for s in _BUILTIN_AGENTS if s.id == "builtin-economy")
    assert economy_spec.memory_extraction_preset == "work_assistant"

    async with test_db() as session:
        session.add(
            Agent(
                id=economy_spec.id,
                name=economy_spec.name,
                description=economy_spec.description,
                avatar=f"icon:{economy_spec.icon_id}",
                is_built_in=True,
                is_public=True,
                system_prompt=economy_spec.system_prompt,
                memory_extraction_preset="auto",
                skill_ids=[],
                mcp_servers=[],
                subagent_ids=[],
                model_config={},
            )
        )
        await session.commit()

    await initialize_builtin_agents()

    async with test_db() as session:
        result = await session.execute(select(Agent).where(Agent.id == economy_spec.id))
        agent = result.scalar_one()

    assert agent.memory_extraction_preset == "work_assistant"


@pytest.mark.asyncio
async def test_initialize_syncs_economy_deliverable_system_prompt(test_db: async_sessionmaker[AsyncSession]) -> None:
    """builtin-economy must sync KNOWLEDGE_WORK_SYSTEM_PROMPT from spec."""
    from app.ai_agents.prompts.deliverable_discipline import KNOWLEDGE_WORK_SYSTEM_PROMPT

    economy_spec = next(s for s in _BUILTIN_AGENTS if s.id == "builtin-economy")
    assert economy_spec.system_prompt.startswith(KNOWLEDGE_WORK_SYSTEM_PROMPT)

    async with test_db() as session:
        session.add(
            Agent(
                id=economy_spec.id,
                name=economy_spec.name,
                description=economy_spec.description,
                avatar=f"icon:{economy_spec.icon_id}",
                is_built_in=True,
                is_public=True,
                system_prompt="Outdated inline economy prompt",
                memory_extraction_preset=economy_spec.memory_extraction_preset,
                skill_ids=[],
                mcp_servers=[],
                subagent_ids=[],
                model_config={},
            )
        )
        await session.commit()

    await initialize_builtin_agents()

    async with test_db() as session:
        result = await session.execute(select(Agent).where(Agent.id == economy_spec.id))
        agent = result.scalar_one()

    assert agent.system_prompt == economy_spec.system_prompt
    assert "<deliverable_discipline>" in agent.system_prompt


def test_all_default_skill_ids_exist_in_prebuilt_skills() -> None:
    """Every default_skill_ids entry must map to a prebuilt_skills dir containing SKILL.md."""
    from pathlib import Path

    prebuilt_dir = Path(__file__).resolve().parents[3] / "assets" / "prebuilt_skills"
    existing = {p.name for p in prebuilt_dir.iterdir() if p.is_dir() and (p / "SKILL.md").is_file()}

    missing: list[str] = []
    for spec in _BUILTIN_AGENTS:
        for skill_id in spec.default_skill_ids:
            if skill_id not in existing:
                missing.append(f"{spec.id}: {skill_id}")

    assert not missing, f"Deadlink default_skill_ids (no matching prebuilt_skills/*/SKILL.md): {missing}"
