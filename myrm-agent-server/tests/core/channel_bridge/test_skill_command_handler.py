"""Tests for ChannelSkillCommandHandler: `[use skill_name(s)]` rewriting of skill-bound slash commands.

Covers single-skill, multi-skill bundle, instruction injection, the translation of the catalog IDs a binding
stores into the names the agent reads, the commands whose skills cannot be loaded, and the handler against the
real skill service on a scratch storage.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from myrm_agent_harness.agent.skill_agent.skill_reference import parse_use_tag, resolve_skill_reference
from myrm_agent_harness.toolkits.storage.local import LocalStorageBackend

from app.channels.types.messages import InboundMessage
from app.core.channel_bridge.skill_command_handler import ChannelSkillCommandHandler
from app.core.skills import prebuilt_sync
from app.core.skills.models import Skill, SkillType
from app.core.skills.providers.local import LocalSkillsProvider
from app.core.skills.runtime_metadata import skill_to_runtime_metadata
from app.core.skills.store.service import SkillsService

_LOCAL_ID = "local::0123456789abcdef"

# A prebuilt skill's ID is its name, so these bindings read the same before and after the translation.
_PREBUILT_NAMES = (
    "daily_report_skill",
    "deploy_skill",
    "test_skill",
    "my-great-skill",
    "skill_a",
    "skill_b",
    "a",
    "b",
    "c",
)


def _skill(skill_id: str, name: str | None = None, skill_type: SkillType = SkillType.PREBUILT) -> Skill:
    return Skill(id=skill_id, type=skill_type, name=name or skill_id, description="", storage_path="")


class _Catalog:
    """Serves what it holds the way the skill service does: only the bound skills that load, in its own order."""

    def __init__(self, *skills: Skill, error: BaseException | None = None) -> None:
        self._skills = {skill.id: skill for skill in skills}
        self._error = error
        self.calls: list[list[str]] = []

    async def get_skills_by_ids(self, skill_ids: list[str]) -> list[Skill]:
        self.calls.append(skill_ids)
        if self._error is not None:
            raise self._error
        return [skill for skill_id, skill in self._skills.items() if skill_id in skill_ids]


def _make_msg(content: str = "/daily-report") -> InboundMessage:
    return InboundMessage(channel="test", sender_id="u1", content=content)


@pytest.fixture
def handler() -> ChannelSkillCommandHandler:
    return ChannelSkillCommandHandler(_Catalog(*(_skill(name) for name in _PREBUILT_NAMES)))


class TestSingleSkillRewrite:
    @pytest.mark.asyncio
    async def test_rewrite_with_args(self, handler: ChannelSkillCommandHandler) -> None:
        result = await handler(_make_msg(), skill_ids=("daily_report_skill",), user_args="generate today's report")
        assert result is not None
        assert result.content == "[use daily_report_skill] generate today's report"

    @pytest.mark.asyncio
    async def test_rewrite_without_args(self, handler: ChannelSkillCommandHandler) -> None:
        result = await handler(_make_msg(), skill_ids=("deploy_skill",), user_args="")
        assert result is not None
        assert result.content == "[use deploy_skill]"

    @pytest.mark.asyncio
    async def test_whitespace_only_args(self, handler: ChannelSkillCommandHandler) -> None:
        result = await handler(_make_msg(), skill_ids=("test_skill",), user_args="   ")
        assert result is not None
        assert result.content == "[use test_skill]"

    @pytest.mark.asyncio
    async def test_hyphenated_skill_id(self, handler: ChannelSkillCommandHandler) -> None:
        result = await handler(_make_msg(), skill_ids=("my-great-skill",), user_args="do stuff")
        assert result is not None
        assert result.content == "[use my-great-skill] do stuff"

    @pytest.mark.asyncio
    async def test_preserves_original_fields(self, handler: ChannelSkillCommandHandler) -> None:
        msg = InboundMessage(
            channel="telegram",
            sender_id="user123",
            content="/deploy",
            chat_id="chat456",
        )
        result = await handler(msg, skill_ids=("deploy_skill",), user_args="staging")
        assert result is not None
        assert result.channel == "telegram"
        assert result.sender_id == "user123"
        assert result.chat_id == "chat456"
        assert result.content == "[use deploy_skill] staging"


class TestEmptySkillIds:
    @pytest.mark.asyncio
    async def test_empty_tuple_returns_none(self, handler: ChannelSkillCommandHandler) -> None:
        result = await handler(_make_msg(), skill_ids=(), user_args="some args")
        assert result is None

    @pytest.mark.asyncio
    async def test_empty_tuple_does_not_consult_the_catalog(self) -> None:
        catalog = _Catalog(_skill("skill_a"))
        result = await ChannelSkillCommandHandler(catalog)(_make_msg(), skill_ids=(), user_args="")
        assert result is None
        assert catalog.calls == []


class TestMultiSkillBundle:
    @pytest.mark.asyncio
    async def test_two_skills(self, handler: ChannelSkillCommandHandler) -> None:
        result = await handler(_make_msg(), skill_ids=("skill_a", "skill_b"), user_args="run both")
        assert result is not None
        assert result.content == "[use skill_a,skill_b] run both"

    @pytest.mark.asyncio
    async def test_three_skills_no_args(self, handler: ChannelSkillCommandHandler) -> None:
        result = await handler(_make_msg(), skill_ids=("a", "b", "c"), user_args="")
        assert result is not None
        assert result.content == "[use a,b,c]"


class TestInstructionInjection:
    @pytest.mark.asyncio
    async def test_instruction_with_single_skill(self, handler: ChannelSkillCommandHandler) -> None:
        result = await handler(
            _make_msg(),
            skill_ids=("skill_a",),
            user_args="do it",
            instruction="be concise",
        )
        assert result is not None
        assert result.content == "[use skill_a] [instruction: be concise] do it"

    @pytest.mark.asyncio
    async def test_instruction_with_bundle(self, handler: ChannelSkillCommandHandler) -> None:
        result = await handler(
            _make_msg(),
            skill_ids=("skill_a", "skill_b"),
            user_args="run",
            instruction="output JSON",
        )
        assert result is not None
        assert result.content == "[use skill_a,skill_b] [instruction: output JSON] run"

    @pytest.mark.asyncio
    async def test_instruction_without_args(self, handler: ChannelSkillCommandHandler) -> None:
        result = await handler(
            _make_msg(),
            skill_ids=("skill_a",),
            user_args="",
            instruction="be brief",
        )
        assert result is not None
        assert result.content == "[use skill_a] [instruction: be brief]"

    @pytest.mark.asyncio
    async def test_empty_instruction_omitted(self, handler: ChannelSkillCommandHandler) -> None:
        result = await handler(
            _make_msg(),
            skill_ids=("skill_a",),
            user_args="args",
            instruction="",
        )
        assert result is not None
        assert "[instruction:" not in result.content
        assert result.content == "[use skill_a] args"


class TestCatalogNames:
    """A binding stores catalog IDs; the tag the agent reads carries names."""

    @pytest.mark.asyncio
    async def test_local_skill_id_is_written_as_its_name(self) -> None:
        catalog = _Catalog(_skill(_LOCAL_ID, "my-notes", SkillType.LOCAL))

        result = await ChannelSkillCommandHandler(catalog)(_make_msg(), skill_ids=(_LOCAL_ID,), user_args="summarize")

        assert result is not None
        assert result.content == "[use my-notes] summarize"
        assert catalog.calls == [[_LOCAL_ID]]

    @pytest.mark.asyncio
    async def test_bundle_follows_the_binding_order_not_the_catalog_order(self) -> None:
        catalog = _Catalog(_skill("daily-report"), _skill(_LOCAL_ID, "my-notes", SkillType.LOCAL))

        result = await ChannelSkillCommandHandler(catalog)(_make_msg(), skill_ids=(_LOCAL_ID, "daily-report"), user_args="go")

        assert result is not None
        assert result.content == "[use my-notes,daily-report] go"

    @pytest.mark.asyncio
    async def test_the_agent_reads_back_the_skills_the_command_is_bound_to(self) -> None:
        catalog = _Catalog(_skill("daily-report"), _skill(_LOCAL_ID, "my-notes", SkillType.LOCAL))

        result = await ChannelSkillCommandHandler(catalog)(_make_msg(), skill_ids=("daily-report", _LOCAL_ID), user_args="go")

        assert result is not None
        tag = parse_use_tag(result.content)
        assert tag is not None
        assert tag.references == ("daily-report", "my-notes")
        assert tag.text == "go"


class TestUnloadableSkills:
    """A command whose skills cannot be loaded is answered with the load-failure reply, never run short."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "bound",
        [("gone",), ("daily-report", "gone"), ("gone", "daily-report")],
        ids=["single", "last-member", "first-member"],
    )
    async def test_one_skill_the_catalog_cannot_load_fails_the_whole_command(
        self, bound: tuple[str, ...], caplog: pytest.LogCaptureFixture
    ) -> None:
        handler = ChannelSkillCommandHandler(_Catalog(_skill("daily-report")))

        with caplog.at_level(logging.WARNING):
            result = await handler(_make_msg(), skill_ids=bound, user_args="go")

        assert result is None
        assert "gone" in caplog.text

    @pytest.mark.asyncio
    async def test_catalog_failure_is_a_failed_command_not_a_crash(self, caplog: pytest.LogCaptureFixture) -> None:
        handler = ChannelSkillCommandHandler(_Catalog(error=RuntimeError("storage unavailable")))

        with caplog.at_level(logging.WARNING):
            result = await handler(_make_msg(), skill_ids=("daily-report",), user_args="go")

        assert result is None
        assert "lookup failed" in caplog.text

    @pytest.mark.asyncio
    async def test_cancellation_during_the_lookup_is_not_swallowed(self) -> None:
        handler = ChannelSkillCommandHandler(_Catalog(error=asyncio.CancelledError()))

        with pytest.raises(asyncio.CancelledError):
            await handler(_make_msg(), skill_ids=("daily-report",), user_args="go")


@pytest_asyncio.fixture
async def service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SkillsService:
    """The real skill service on a scratch storage, with the curated prebuilt skills enabled."""
    monkeypatch.setattr(prebuilt_sync, "_synced", False)
    storage = LocalStorageBackend(str(tmp_path / "storage"))
    svc = SkillsService(storage=storage)
    synced = await prebuilt_sync.sync_prebuilt_seeds(storage)
    await svc.user_config.ensure_prebuilt_enabled_after_sync(list(synced.skill_ids))
    return svc


class TestAgainstTheSkillService:
    """The loadable skills are the ones the service lists: enabled, and gated like the runtime gates them."""

    @pytest.mark.asyncio
    async def test_local_skill_command_names_the_skill_the_agent_resolves_while_it_is_enabled(
        self, tmp_path: Path, service: SkillsService
    ) -> None:
        skill_dir = tmp_path / "local-skills" / "probe-local"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            "---\nname: probe-local\ndescription: A local probe skill\n---\n# probe-local\n", encoding="utf-8"
        )
        local = LocalSkillsProvider([str(tmp_path / "local-skills")]).scan_all()[0]
        handler = ChannelSkillCommandHandler(service)
        config = await service.user_config.get_config()

        with patch("app.core.skills.store.reader.list_local_skills", AsyncMock(return_value=[local])):
            config.enabled_local_skill_ids = [local.id]
            await service.user_config.save_config(config)
            enabled = await handler(_make_msg(), skill_ids=(local.id,), user_args="go")

            config.enabled_local_skill_ids = []
            await service.user_config.save_config(config)
            disabled = await handler(_make_msg(), skill_ids=(local.id,), user_args="go")

        assert enabled is not None
        assert enabled.content == "[use probe-local] go"
        tag = parse_use_tag(enabled.content)
        assert tag is not None
        runtime_skill = resolve_skill_reference(tag.references[0], [skill_to_runtime_metadata(local)])
        assert runtime_skill is not None
        assert runtime_skill.storage_skill_id == local.id
        assert disabled is None

    @pytest.mark.asyncio
    async def test_prebuilt_skill_command_keeps_the_skill_id_as_its_name_until_the_skill_is_disabled(
        self, service: SkillsService
    ) -> None:
        handler = ChannelSkillCommandHandler(service)
        config = await service.user_config.get_config()
        prebuilt_id = sorted(config.enabled_prebuilt_ids)[0]

        with patch("app.core.skills.store.reader.list_local_skills", AsyncMock(return_value=[])):
            enabled = await handler(_make_msg(), skill_ids=(prebuilt_id,), user_args="go")

            config.enabled_prebuilt_ids = [skill_id for skill_id in config.enabled_prebuilt_ids if skill_id != prebuilt_id]
            await service.user_config.save_config(config)
            disabled = await handler(_make_msg(), skill_ids=(prebuilt_id,), user_args="go")

        assert enabled is not None
        assert enabled.content == f"[use {prebuilt_id}] go"
        assert disabled is None
