"""A scheduled agent run from its prompt to its verified result: what ``_run_once`` assembles around the agent.

The agent, the saved configuration and the services a step consults are replaced; the assembly of the run (prompt, agent
parameters, stream, verification, clean-up) is the real one.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import ExitStack, contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from myrm_agent_harness.toolkits.cron.types import (
    CronJob,
    DeliveryConfig,
    JobResult,
    JobStatus,
    JobType,
    Schedule,
    ScheduleKind,
    SessionTarget,
)

from app.ai_agents.agents import GeneralAgentParams
from app.ai_agents.general_agent import GeneralAgent
from app.core.cron.adapters.agent_runner import AgentJobRunner
from app.core.cron.adapters.agent_runner.profile import CronAgentProfileBootstrap
from app.core.cron.adapters.agent_runner.support import _build_effective_prompt
from app.core.types import ModelConfig

_RUNNER = "app.core.cron.adapters.agent_runner.runner"
_RUNTIME_CONTEXT: dict[str, object] = {"clock": "2026-03-10T09:00:00Z"}
_DONE: list[dict[str, object]] = [
    {"type": "message", "data": "report ready"},
    {"type": "message_end", "usage": {"total_tokens": 7}},
]
_FAILED: list[dict[str, object]] = [{"type": "error", "error": "provider overloaded", "error_type": "LLMError"}]


def _job(**overrides: object) -> CronJob:
    fields: dict[str, object] = {
        "id": "cron-1",
        "name": "Daily report",
        "job_type": JobType.AGENT,
        "schedule": Schedule(kind=ScheduleKind.CRON, expr="0 9 * * *"),
        "status": JobStatus.ACTIVE,
        "prompt": "Generate the report.",
        "delivery": DeliveryConfig(channel="chat"),
        "timeout_seconds": 300,
    }
    fields.update(overrides)
    return CronJob(**fields)  # type: ignore[arg-type]


class _Env:
    """The stand-ins one scheduled run consults, and what the run did to them."""

    def __init__(self, events: list[dict[str, object]]) -> None:
        self.events = events
        self.prompts: list[str] = []
        self.agent = MagicMock(spec=GeneralAgent)
        self.agent.model_cfg = SimpleNamespace(model="test-model")
        self.agent.process_stream = self._process_stream
        self.create_agent = MagicMock(return_value=self.agent)
        self.finalize = AsyncMock()
        self.release_lease = MagicMock()
        self.ensure_chat_source = AsyncMock()
        self.resolve_shared_contexts = AsyncMock(return_value=[])

    async def _process_stream(self, *, query: str, **_kwargs: object) -> AsyncIterator[dict[str, object]]:
        self.prompts.append(query)
        for event in self.events:
            yield event

    @property
    def params(self) -> GeneralAgentParams:
        params: GeneralAgentParams = self.create_agent.call_args.args[0]
        return params


@contextmanager
def _scheduled_run(
    events: list[dict[str, object]] | None = None,
    *,
    profile: CronAgentProfileBootstrap | None = None,
    untrusted: bool = False,
    chains: tuple[list[ModelConfig], list[ModelConfig]] = ([], []),
) -> Iterator[_Env]:
    """Run ``_run_once`` against an agent whose stream replays ``events``, with the budget gate open."""
    env = _Env(_DONE if events is None else events)
    saved_configs = SimpleNamespace(
        providers_dict={},
        retrieval_dict=None,
        personal_settings_dict={},
        search_cfg=None,
        search_is_user_configured=False,
        security_config_dict={},
        oauth_credentials_dict=None,
    )
    stand_ins: dict[str, object] = {
        "app.services.budget.enforcer.should_block_execution": AsyncMock(return_value=False),
        f"{_RUNNER}.is_untrusted_ingress_active": MagicMock(return_value=untrusted),
        "app.core.channel_bridge.config_loader.load_user_configs": AsyncMock(return_value=saved_configs),
        "app.core.channel_bridge.config_parsers.extract_embedding_config": MagicMock(return_value=None),
        "app.core.channel_bridge.config_parsers.extract_fallback_model_configs": MagicMock(return_value=(None, None)),
        "app.core.channel_bridge.config_parsers.resolve_chat_fallback_chains_from_providers": MagicMock(return_value=chains),
        "app.core.channel_bridge.config_parsers.resolve_vision_fallback_chain_for_agent": MagicMock(return_value=(None, [])),
        "app.core.channel_bridge.model_resolver.resolve_model_config": MagicMock(
            return_value=ModelConfig(model="openai/test-model", api_key="key")
        ),
        f"{_RUNNER}.resolve_cron_agent_profile": AsyncMock(return_value=profile or CronAgentProfileBootstrap()),
        "app.services.memory.shared_context.shared_context.resolve_shared_context_ids": env.resolve_shared_contexts,
        "app.services.chat.chat_crud._ChatCrudMixin.ensure_chat_source": env.ensure_chat_source,
        "app.ai_agents.agents.AgentFactory.create_general_agent": env.create_agent,
        f"{_RUNNER}.grant_run_lease": MagicMock(return_value="lease"),
        f"{_RUNNER}.release_run_lease": env.release_lease,
        "app.services.agent.runtime_context.build_agent_runtime_context": AsyncMock(return_value=_RUNTIME_CONTEXT),
        "app.services.agent.session_credential_assembler.assemble_session_credentials": AsyncMock(return_value=MagicMock()),
        "app.services.agent.execution_cache.finalize_agent_session": env.finalize,
    }
    with ExitStack() as stack:
        for target, stand_in in stand_ins.items():
            stack.enter_context(patch(target, stand_in))
        yield env


class TestRunToTheEnd:
    async def test_a_finished_run_returns_the_answer_and_releases_everything_it_took(self) -> None:
        job = _job()

        with _scheduled_run() as env:
            result = await AgentJobRunner()._run_once(job)

        assert result.success is True
        assert result.output == "report ready"
        assert result.metadata is not None
        assert result.metadata["model"] == "test-model"
        assert env.agent.approval_session_key == "cron:cron-1"
        assert (env.params.channel_name, env.params.unattended_mode) == ("cron", True)
        env.finalize.assert_awaited_once_with(
            env.agent, chat_id=None, agent_id=env.params.agent_id, extra_context=_RUNTIME_CONTEXT
        )
        env.release_lease.assert_called_once_with("lease")

    async def test_the_head_of_each_fallback_chain_stands_in_when_no_single_fallback_is_saved(self) -> None:
        main_chain = [ModelConfig(model="a/main", api_key="k"), ModelConfig(model="b/main", api_key="k")]
        lite_chain = [ModelConfig(model="a/lite", api_key="k")]

        with _scheduled_run(chains=(main_chain, lite_chain)) as env:
            await AgentJobRunner()._run_once(_job())

        assert env.params.fallback_model_cfgs == main_chain
        assert env.params.fallback_model_cfg == main_chain[0]
        assert env.params.fallback_lite_model_cfgs == lite_chain
        assert env.params.fallback_lite_model_cfg == lite_chain[0]


class TestPrompt:
    async def test_a_daily_job_starts_with_the_days_history_and_ends_with_the_trigger_context(self) -> None:
        job = _job(session_target=SessionTarget.DAILY)

        with (
            _scheduled_run() as env,
            patch(f"{_RUNNER}._build_daily_context", AsyncMock(return_value="Yesterday: two reports")),
        ):
            await AgentJobRunner()._run_once(job, context="Trigger: webhook")

        assert env.prompts == [f"Yesterday: two reports\n\n{_build_effective_prompt(job)}\n\nTrigger: webhook"]

    async def test_a_daily_job_without_history_runs_its_own_prompt(self) -> None:
        job = _job(session_target=SessionTarget.DAILY)

        with _scheduled_run() as env, patch(f"{_RUNNER}._build_daily_context", AsyncMock(return_value="")):
            await AgentJobRunner()._run_once(job)

        assert env.prompts == [_build_effective_prompt(job)]


class TestGoalQueue:
    async def test_a_job_of_a_chat_with_an_active_goal_is_queued_instead_of_run(self) -> None:
        with (
            _scheduled_run() as env,
            patch.object(AgentJobRunner, "_try_enqueue_if_goal_active", AsyncMock(return_value=True)) as enqueue,
        ):
            job = _job(chat_id="chat-1")
            result = await AgentJobRunner()._run_once(job, context="Trigger: webhook")

        enqueue.assert_awaited_once_with(job, context="Trigger: webhook")
        assert (result.success, result.output) == (True, "cron job enqueued as goal (active goal exists)")
        env.create_agent.assert_not_called()

    async def test_a_non_owners_run_is_never_queued_in_the_owners_chat(self) -> None:
        with (
            _scheduled_run(untrusted=True) as env,
            patch.object(AgentJobRunner, "_try_enqueue_if_goal_active", AsyncMock(return_value=True)) as enqueue,
        ):
            result = await AgentJobRunner()._run_once(_job(chat_id="chat-1"))

        enqueue.assert_not_awaited()
        assert result.success is True
        env.create_agent.assert_called_once()

    async def test_the_session_layer_decides_whether_a_job_is_queued(self) -> None:
        job = _job(chat_id="chat-1")

        with patch("app.core.cron.adapters.agent_runner.session.try_enqueue_if_goal_active", AsyncMock(return_value=True)) as ask:
            assert await AgentJobRunner()._try_enqueue_if_goal_active(job, context="ctx") is True

        ask.assert_awaited_once_with(job, context="ctx")


class TestContexts:
    async def test_the_shared_contexts_of_the_job_reach_the_agent(self) -> None:
        job = _job(chat_id="chat-1")

        with (
            _scheduled_run() as env,
            patch.object(AgentJobRunner, "_try_enqueue_if_goal_active", AsyncMock(return_value=False)),
        ):
            env.resolve_shared_contexts.return_value = ["ctx-1", "ctx-2"]
            await AgentJobRunner()._run_once(job)

        env.resolve_shared_contexts.assert_awaited_once_with(
            agent_id=job.agent_id, channel_id="cron", cron_id="cron-1", conversation_id="chat-1", task_id="cron-1"
        )
        assert env.params.memory_shared_context_ids == ["ctx-1", "ctx-2"]

    async def test_a_failed_lookup_of_shared_contexts_does_not_fail_the_run(self) -> None:
        with _scheduled_run() as env:
            env.resolve_shared_contexts.side_effect = RuntimeError("context store unavailable")
            result = await AgentJobRunner()._run_once(_job())

        assert result.success is True
        assert env.params.memory_shared_context_ids == []

    @pytest.mark.parametrize(
        ("session_target", "marked"),
        [(SessionTarget.ISOLATED, True), (SessionTarget.DAILY, True), (SessionTarget.MAIN, False)],
    )
    async def test_a_job_bound_to_a_chat_marks_it_cron_sourced_unless_it_runs_in_the_main_chat(
        self, session_target: SessionTarget, marked: bool
    ) -> None:
        with (
            _scheduled_run() as env,
            patch.object(AgentJobRunner, "_try_enqueue_if_goal_active", AsyncMock(return_value=False)),
            patch(f"{_RUNNER}._build_daily_context", AsyncMock(return_value="")),
        ):
            await AgentJobRunner()._run_once(_job(chat_id="chat-1", session_target=session_target))

        if marked:
            env.ensure_chat_source.assert_awaited_once_with("chat-1", "cron")
        else:
            env.ensure_chat_source.assert_not_awaited()


class TestVerification:
    async def test_post_run_verification_judges_the_result_when_the_profile_asks_for_it(self) -> None:
        job = _job()
        verdict = JobResult(success=False, error="the report is missing its summary")

        with (
            _scheduled_run(profile=CronAgentProfileBootstrap(cron_post_run_verify=True)) as env,
            patch(
                "app.core.cron.adapters.post_run_verification.apply_cron_post_run_verification",
                AsyncMock(return_value=verdict),
            ) as verify,
        ):
            result = await AgentJobRunner()._run_once(job)

        assert result is verdict
        agent, verified_job, judged = verify.await_args_list[-1].args
        assert (agent, verified_job, judged.success) == (env.agent, job, True)
        assert verify.await_args_list[-1].kwargs["enabled"] is True
        assert 0 < verify.await_args_list[-1].kwargs["timeout_seconds"] <= 300

    async def test_no_post_run_verification_runs_unless_the_profile_asks_for_it(self) -> None:
        with (
            _scheduled_run(),
            patch("app.core.cron.adapters.post_run_verification.apply_cron_post_run_verification", AsyncMock()) as verify,
        ):
            result = await AgentJobRunner()._run_once(_job())

        verify.assert_not_awaited()
        assert result.success is True

    async def test_acceptance_criteria_judge_a_successful_run_within_the_time_left(self) -> None:
        job = _job(acceptance_criteria=({"kind": "contains", "value": "three risks"},))
        verdict = JobResult(success=False, error="the report names two risks")

        with (
            _scheduled_run(),
            patch(
                "app.core.cron.adapters.acceptance_verification.apply_acceptance_criteria_verification",
                AsyncMock(return_value=verdict),
            ) as judge,
        ):
            result = await AgentJobRunner()._run_once(job)

        assert result is verdict
        judged_job, judged = judge.await_args_list[-1].args
        assert (judged_job, judged.success, judged.output) == (job, True, "report ready")
        assert 0 < judge.await_args_list[-1].kwargs["timeout_seconds"] <= 300

    async def test_a_failed_run_is_not_judged_against_its_acceptance_criteria(self) -> None:
        job = _job(acceptance_criteria=({"kind": "contains", "value": "three risks"},))

        with (
            _scheduled_run(_FAILED),
            patch("app.core.cron.adapters.acceptance_verification.apply_acceptance_criteria_verification", AsyncMock()) as judge,
        ):
            result = await AgentJobRunner()._run_once(job)

        judge.assert_not_awaited()
        assert (result.success, result.error) == (False, "LLMError: provider overloaded")


class TestWorkflowTemplate:
    async def test_a_template_job_runs_through_the_workflow_stream_instead_of_the_agent(self) -> None:
        job = _job(workflow_template_id="wf-1", workflow_template_args={"topic": "sales"})

        async def workflow_events() -> AsyncIterator[dict[str, object]]:
            for event in _DONE:
                yield event

        with (
            _scheduled_run() as env,
            patch("app.services.workflow_templates.validation.validate_cron_template_at_execution", return_value=None),
            patch(
                "app.services.agent.stream_session.stream_lane_factory.create_dynamic_workflow_stream",
                return_value=workflow_events(),
            ) as create_stream,
        ):
            result = await AgentJobRunner()._run_once(job)

        assert (result.success, result.output) == (True, "report ready")
        assert env.prompts == []
        assert create_stream.call_args.args == (env.params,)
        assert create_stream.call_args.kwargs == {
            "cancel_token": None,
            "workflow_template_id": "wf-1",
            "workflow_template_args": {"topic": "sales"},
            "unattended": True,
        }
        assert env.params.message_id is not None
        assert env.params.message_id.startswith("cron-cron-1-")


class TestTimeBudget:
    async def test_a_run_over_its_time_budget_fails_without_a_repeat_and_still_cleans_up(self) -> None:
        with (
            _scheduled_run() as env,
            patch(f"{_RUNNER}._consume_stream", AsyncMock(side_effect=asyncio.TimeoutError())),
        ):
            result = await AgentJobRunner()._run_once(_job(timeout_seconds=10))

        assert (result.success, result.error, result.retry_safe) == (False, "agent timed out after 10s", False)
        env.finalize.assert_awaited_once()
        env.release_lease.assert_called_once_with("lease")
