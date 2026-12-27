"""Additional tests for _tool_guards — branch coverage for rare paths.

Covers pre-call guard branches (e-stop KILL_ALL, turn budget BREAK,
loop feed, sandbox boundary, circuit breaker "any", tracker-backed loop
feed, ToolStuck re-raise) and post-call guard branches (steering
activation, empty output, rules append, post sandbox boundary,
non-ToolMessage passthrough, completion verification tagging).
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.messages import ToolMessage

from myrm_agent_harness.agent.middlewares.tooling._tool_guards import (
    PreCallResult,
    run_post_call_guards,
    run_pre_call_guards,
)
from myrm_agent_harness.agent.security.guards.context_budget import BudgetAction
from myrm_agent_harness.agent.security.guards.estop import EStopLevel, EStopState
from myrm_agent_harness.agent.security.guards.loop_guard import (
    CallRecord,
    LoopAction,
    LoopGuard,
    SuccessLevel,
    VerificationCategory,
)
from myrm_agent_harness.agent.security.guards.loop_guard.types import ITERATION_BUDGET_KIND
from myrm_agent_harness.agent.security.guards.tool_turn_budget_guard import (
    TurnBudgetAction,
)


def _request(args: dict[str, object] | None = None) -> MagicMock:
    request = MagicMock()
    request.tool_call = {"args": args or {}}
    request.tool = MagicMock()
    return request


def _loop_guard(verdict: object, metrics: object | None = None) -> MagicMock:
    guard = MagicMock()
    guard.pre_check.return_value = verdict
    if metrics is not None:
        guard.get_metrics.return_value = metrics
    return guard


def _metrics(total_calls: int = 1) -> MagicMock:
    m = MagicMock()
    m.total_calls = total_calls
    m.detection_rate = 0.0
    m.avg_streak = 0
    m.param_change_rate = 0.0
    m.effective_follow_rate = 0.0
    return m


def _allow_verdict() -> MagicMock:
    v = MagicMock()
    v.action = LoopAction.ALLOW
    v.backoff_hint = None
    return v


def _base_pre_patches():
    """Patches needed to reach the loop guard in run_pre_call_guards."""
    return (
        patch(
            "myrm_agent_harness.agent.hooks.executor.fire_hook",
            new_callable=AsyncMock,
            return_value=MagicMock(blocked=False, updated_input=None),
        ),
        patch(
            "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_estop",
            return_value=None,
        ),
        patch(
            "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_circuit_breaker",
            return_value=None,
        ),
        patch(
            "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.get_token_tracker",
            return_value=None,
        ),
        patch(
            "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.record_decision",
        ),
        patch(
            "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.get_steering_token",
            return_value=None,
        ),
        patch(
            "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_trust_attenuation",
            return_value=None,
        ),
        patch(
            "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_tool_params_pii",
            return_value=None,
        ),
        patch(
            "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.get_tool_turn_budget_guard",
        ),
        patch(
            "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.resolve_turn_budget_units",
            return_value=1,
        ),
    )


class TestPreCallRareBranches:
    @pytest.mark.asyncio
    async def test_estop_kill_all_prefixes_emergency(self) -> None:
        estop = EStopState(
            level=EStopLevel.KILL_ALL,
            reason="user requested",
            activated_at=0.0,
            activated_by="user",
        )
        with (
            patch(
                "myrm_agent_harness.agent.hooks.executor.fire_hook",
                new_callable=AsyncMock,
                return_value=MagicMock(blocked=False, updated_input=None),
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_estop",
                return_value=estop,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.record_decision",
            ),
        ):
            result = await run_pre_call_guards(_request(), "bash_code_execute_tool", "c1", {})
        assert isinstance(result, ToolMessage)
        assert result.content.startswith("EMERGENCY:")

    @pytest.mark.asyncio
    async def test_circuit_breaker_any_blocks(self) -> None:
        registry = MagicMock()
        registry.get_all.return_value = {"any"}
        with (
            patch(
                "myrm_agent_harness.agent.hooks.executor.fire_hook",
                new_callable=AsyncMock,
                return_value=MagicMock(blocked=False, updated_input=None),
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._circuit_breaker.get_terminal_errors",
                return_value=registry,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.record_decision",
            ),
        ):
            result = await run_pre_call_guards(_request(), "web_search_tool", "c2", {})
        assert isinstance(result, ToolMessage)
        assert "circuit breaker" in result.content.lower()

    @pytest.mark.asyncio
    async def test_turn_budget_break_returns_error(self) -> None:
        verdict = MagicMock()
        verdict.action = TurnBudgetAction.BREAK
        verdict.reason = "Turn budget exhausted"
        verdict.tool_count = 5
        verdict.tool_limit = 5
        verdict.tool_remaining = 0
        budget_guard = MagicMock()
        budget_guard.check.return_value = verdict
        with (
            patch(
                "myrm_agent_harness.agent.hooks.executor.fire_hook",
                new_callable=AsyncMock,
                return_value=MagicMock(blocked=False, updated_input=None),
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_estop",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_circuit_breaker",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.get_token_tracker",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.get_tool_turn_budget_guard",
                return_value=budget_guard,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.resolve_turn_budget_units",
                return_value=1,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.record_decision",
            ),
        ):
            result = await run_pre_call_guards(
                _request(),
                "bash_code_execute_tool",
                "c3",
                {},
                get_loop_guard_fn=lambda: _loop_guard(_allow_verdict()),
            )
        assert isinstance(result, ToolMessage)
        assert "Turn budget exhausted" in result.content

    @pytest.mark.asyncio
    async def test_loop_guard_feed_output_tokens_when_tracker_has_last_call(
        self,
    ) -> None:
        tracker = MagicMock()
        tracker.usage.last_call.completion_tokens = 42
        tracker.call_count = 7
        loop_guard = MagicMock()
        loop_guard.pre_check.return_value = _allow_verdict()
        loop_guard.get_metrics.return_value = _metrics()
        budget_guard = MagicMock()
        budget_guard.check.return_value = MagicMock(action=TurnBudgetAction.ALLOW)
        with (
            patch(
                "myrm_agent_harness.agent.hooks.executor.fire_hook",
                new_callable=AsyncMock,
                return_value=MagicMock(blocked=False, updated_input=None),
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_estop",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_circuit_breaker",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.get_token_tracker",
                return_value=tracker,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.get_tool_turn_budget_guard",
                return_value=budget_guard,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.resolve_turn_budget_units",
                return_value=1,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.record_decision",
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.get_steering_token",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_trust_attenuation",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_tool_params_pii",
                return_value=None,
            ),
        ):
            result = await run_pre_call_guards(
                _request(),
                "bash_code_execute_tool",
                "c5",
                {},
                get_loop_guard_fn=lambda: loop_guard,
            )
        loop_guard.feed_output_tokens.assert_called_once_with(7, 42, has_tool_call=True)
        assert isinstance(result, PreCallResult)

    @pytest.mark.asyncio
    async def test_sandbox_boundary_loop_kind_emits_special_event(self) -> None:
        verdict = MagicMock()
        verdict.action = LoopAction.BREAK
        verdict.reason = "Escaped sandbox"
        verdict.backoff_hint = "none"
        verdict.loop_kind = "sandbox_boundary"
        mock_emit = AsyncMock()
        with (
            patch(
                "myrm_agent_harness.agent.hooks.executor.fire_hook",
                new_callable=AsyncMock,
                return_value=MagicMock(blocked=False, updated_input=None),
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_estop",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_circuit_breaker",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.get_token_tracker",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call._emit_loop_guard_event",
                mock_emit,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.record_decision",
            ),
        ):
            result = await run_pre_call_guards(
                _request(),
                "bash_code_execute_tool",
                "c6",
                {},
                get_loop_guard_fn=lambda: _loop_guard(verdict),
            )
        mock_emit.assert_called_once_with("sandbox_boundary", "bash_code_execute_tool", "sandbox_boundary", "error")
        assert isinstance(result, ToolMessage)

    @pytest.mark.asyncio
    async def test_pre_check_unknown_exception_re_raises(self) -> None:
        guard = MagicMock()
        guard.pre_check.side_effect = RuntimeError("boom")

        class _LoopGuard:
            def pre_check(self, *a, **kw):
                raise RuntimeError("boom")

            def get_metrics(self):
                return _metrics()

        with (
            patch(
                "myrm_agent_harness.agent.hooks.executor.fire_hook",
                new_callable=AsyncMock,
                return_value=MagicMock(blocked=False, updated_input=None),
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_estop",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_circuit_breaker",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.get_token_tracker",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.record_decision",
            ),
            pytest.raises(RuntimeError),
        ):
            await run_pre_call_guards(
                _request(),
                "bash_code_execute_tool",
                "c7",
                {},
                get_loop_guard_fn=lambda: _LoopGuard(),
            )

    @pytest.mark.asyncio
    async def test_trust_attenuation_blocks(self) -> None:
        with (
            patch(
                "myrm_agent_harness.agent.hooks.executor.fire_hook",
                new_callable=AsyncMock,
                return_value=MagicMock(blocked=False, updated_input=None),
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_estop",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_circuit_breaker",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.get_token_tracker",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.get_tool_turn_budget_guard",
                return_value=MagicMock(
                    check=MagicMock(return_value=MagicMock(action=TurnBudgetAction.ALLOW)),
                    record=MagicMock(),
                ),
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.resolve_turn_budget_units",
                return_value=1,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.record_decision",
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.get_steering_token",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_trust_attenuation",
                return_value="Trust attenuated: agent changed",
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_tool_params_pii",
                return_value=None,
            ),
        ):
            result = await run_pre_call_guards(
                _request(),
                "bash_code_execute_tool",
                "c8",
                {},
                get_loop_guard_fn=lambda: _loop_guard(_allow_verdict()),
            )
        assert isinstance(result, ToolMessage)
        assert "Trust attenuated" in result.content

    @pytest.mark.asyncio
    async def test_pii_params_blocks(self) -> None:
        with (
            patch(
                "myrm_agent_harness.agent.hooks.executor.fire_hook",
                new_callable=AsyncMock,
                return_value=MagicMock(blocked=False, updated_input=None),
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_estop",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_circuit_breaker",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.get_token_tracker",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.get_tool_turn_budget_guard",
                return_value=MagicMock(
                    check=MagicMock(return_value=MagicMock(action=TurnBudgetAction.ALLOW)),
                    record=MagicMock(),
                ),
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.resolve_turn_budget_units",
                return_value=1,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.record_decision",
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.get_steering_token",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_trust_attenuation",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_tool_params_pii",
                return_value="PII detected in params",
            ),
        ):
            result = await run_pre_call_guards(
                _request(),
                "bash_code_execute_tool",
                "c9",
                {},
                get_loop_guard_fn=lambda: _loop_guard(_allow_verdict()),
            )
        assert isinstance(result, ToolMessage)
        assert "PII detected" in result.content

    @pytest.mark.asyncio
    async def test_steering_active_skips(self) -> None:
        steering = MagicMock()
        steering.is_active = True
        with (
            patch(
                "myrm_agent_harness.agent.hooks.executor.fire_hook",
                new_callable=AsyncMock,
                return_value=MagicMock(blocked=False, updated_input=None),
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_estop",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_circuit_breaker",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.get_token_tracker",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.get_tool_turn_budget_guard",
                return_value=MagicMock(
                    check=MagicMock(return_value=MagicMock(action=TurnBudgetAction.ALLOW)),
                    record=MagicMock(),
                ),
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.resolve_turn_budget_units",
                return_value=1,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.record_decision",
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.get_steering_token",
                return_value=steering,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_trust_attenuation",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_tool_params_pii",
                return_value=None,
            ),
        ):
            result = await run_pre_call_guards(
                _request(),
                "bash_code_execute_tool",
                "c10",
                {},
                get_loop_guard_fn=lambda: _loop_guard(_allow_verdict()),
            )
        assert isinstance(result, ToolMessage)
        assert "skipped" in result.content.lower()

    @pytest.mark.asyncio
    async def test_invalid_tool_returns_invalid_tool_error(self) -> None:
        request = _request()
        request.tool = None
        with (
            patch(
                "myrm_agent_harness.agent.hooks.executor.fire_hook",
                new_callable=AsyncMock,
                return_value=MagicMock(blocked=False, updated_input=None),
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_estop",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_circuit_breaker",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.get_token_tracker",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.get_tool_turn_budget_guard",
                return_value=MagicMock(
                    check=MagicMock(return_value=MagicMock(action=TurnBudgetAction.ALLOW)),
                    record=MagicMock(),
                ),
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.resolve_turn_budget_units",
                return_value=1,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.record_decision",
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.get_steering_token",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_trust_attenuation",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.pre_call.check_tool_params_pii",
                return_value=None,
            ),
        ):
            result = await run_pre_call_guards(
                request,
                "ghost_tool",
                "c11",
                {},
                get_loop_guard_fn=lambda: _loop_guard(_allow_verdict()),
            )
        assert isinstance(result, ToolMessage)
        assert "not a valid tool" in result.content


class TestPostCallRareBranches:
    def _post_patches(self, budget_action: BudgetAction = BudgetAction.OK):
        budget_verdict = MagicMock()
        budget_verdict.action = budget_action
        budget_verdict.reason = "budget reason"
        budget_verdict.content = "truncated content"
        return (
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.post_call.get_context_budget_guard",
                return_value=MagicMock(check_and_truncate=MagicMock(return_value=budget_verdict)),
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.post_call.record_decision",
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.post_call.emit_archive_restore_block_status",
                new_callable=AsyncMock,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._mutation_verifier.record_mutation_result",
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.post_call.run_content_validation",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.security.guards.taint_tracker.get_taint_tracker",
                return_value=MagicMock(record_tool_output=MagicMock()),
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.post_call.check_tool_result_pii",
            ),
            patch(
                "myrm_agent_harness.agent.workspace_rules.tracker.check_and_append_rules",
                return_value=None,
            ),
            patch(
                "myrm_agent_harness.agent.hooks.executor.fire_hook",
                new_callable=AsyncMock,
                return_value=MagicMock(blocked=False, all_succeeded=True),
            ),
        )

    def _enter_patches(self, *extra):
        from contextlib import ExitStack

        stack = ExitStack()
        for p in self._post_patches():
            stack.enter_context(p)
        for p in extra:
            stack.enter_context(p)
        return stack

    @pytest.mark.asyncio
    async def test_non_tool_message_passthrough(self) -> None:
        sentinel = MagicMock()
        result = await run_post_call_guards(
            sentinel,
            "tool",
            "c",
            {},
            loop_guard=MagicMock(),
            loop_verdict=_allow_verdict(),
            steering_token=None,
        )
        assert result is sentinel

    @pytest.mark.asyncio
    async def test_empty_output_replaced(self) -> None:
        post_verdict = MagicMock()
        post_verdict.action = LoopAction.ALLOW
        loop_guard = MagicMock()
        loop_guard.record_result.return_value = post_verdict
        with self._enter_patches(
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.post_call.check_tool_result_pii",
                return_value=(
                    ToolMessage(content="(no output)", name="t", tool_call_id="c"),
                    "(no output)",
                ),
            ),
        ):
            msg = ToolMessage(content="", name="t", tool_call_id="c")
            result = await run_post_call_guards(
                msg,
                "t",
                "c",
                {},
                loop_guard=loop_guard,
                loop_verdict=_allow_verdict(),
                steering_token=None,
            )
        assert "(no output)" in result.content

    @pytest.mark.asyncio
    async def test_rules_append_appended_to_content(self) -> None:
        post_verdict = MagicMock()
        post_verdict.action = LoopAction.ALLOW
        loop_guard = MagicMock()
        loop_guard.record_result.return_value = post_verdict
        with self._enter_patches(
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.post_call.check_tool_result_pii",
                return_value=(
                    ToolMessage(content="output", name="t", tool_call_id="c"),
                    "output",
                ),
            ),
            patch(
                "myrm_agent_harness.agent.workspace_rules.tracker.check_and_append_rules",
                return_value="\nRule: do not delete",
            ),
        ):
            msg = ToolMessage(content="output", name="t", tool_call_id="c")
            result = await run_post_call_guards(
                msg,
                "t",
                "c",
                {},
                loop_guard=loop_guard,
                loop_verdict=_allow_verdict(),
                steering_token=None,
            )
        assert "Rule: do not delete" in result.content

    @pytest.mark.asyncio
    async def test_post_sandbox_boundary_emits_special_event(self) -> None:
        post_verdict = MagicMock()
        post_verdict.action = LoopAction.BREAK
        post_verdict.reason = "boundary"
        post_verdict.loop_kind = "sandbox_boundary"
        loop_guard = MagicMock()
        loop_guard.record_result.return_value = post_verdict
        mock_emit = AsyncMock()
        with self._enter_patches(
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.post_call._emit_loop_guard_event",
                mock_emit,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.post_call.check_tool_result_pii",
                return_value=(
                    ToolMessage(content="o", name="t", tool_call_id="c"),
                    "o",
                ),
            ),
        ):
            msg = ToolMessage(content="o", name="t", tool_call_id="c")
            await run_post_call_guards(
                msg,
                "t",
                "c",
                {},
                loop_guard=loop_guard,
                loop_verdict=_allow_verdict(),
                steering_token=None,
            )
        mock_emit.assert_called_once_with("sandbox_boundary", "t", "sandbox_boundary", "error")

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("pre_hint", "post_hint", "expected_hint"),
        [
            ("vary the arguments", None, "vary the arguments"),
            (None, "change the approach", "change the approach"),
            ("vary the arguments", "change the approach", "vary the arguments"),
        ],
    )
    async def test_loop_warn_hint_appended_to_tool_message(
        self, pre_hint: str | None, post_hint: str | None, expected_hint: str
    ) -> None:
        pre_verdict = MagicMock()
        pre_verdict.action = LoopAction.WARN
        pre_verdict.backoff_hint = pre_hint
        post_verdict = MagicMock()
        post_verdict.action = LoopAction.WARN
        post_verdict.reason = "repeated identical calls"
        post_verdict.backoff_hint = post_hint
        post_verdict.loop_kind = "repetition"
        loop_guard = MagicMock()
        loop_guard.record_result.return_value = post_verdict
        mock_emit = AsyncMock()
        with self._enter_patches(
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.post_call.check_tool_result_pii",
                return_value=(ToolMessage(content="o", name="t", tool_call_id="c"), "o"),
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.post_call._emit_loop_guard_event",
                mock_emit,
            ),
        ):
            result = await run_post_call_guards(
                ToolMessage(content="o", name="t", tool_call_id="c"),
                "t",
                "c",
                {},
                loop_guard=loop_guard,
                loop_verdict=pre_verdict,
                steering_token=None,
            )
        assert result.content == f"o\n\nLoop detected: {expected_hint}"
        mock_emit.assert_called_once_with("loop_guard_warn", "t", "repetition", "warning")

    @pytest.mark.asyncio
    async def test_budget_nudge_is_labelled_as_round_budget_not_loop(self) -> None:
        pre_verdict = MagicMock()
        pre_verdict.action = LoopAction.WARN
        pre_verdict.backoff_hint = "Finalize work immediately. Stop exploring."
        pre_verdict.loop_kind = ITERATION_BUDGET_KIND
        post_verdict = MagicMock()
        post_verdict.action = LoopAction.ALLOW
        post_verdict.backoff_hint = ""
        loop_guard = MagicMock()
        loop_guard.record_result.return_value = post_verdict
        with self._enter_patches(
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.post_call.check_tool_result_pii",
                return_value=(ToolMessage(content="o", name="t", tool_call_id="c"), "o"),
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.post_call._emit_loop_guard_event",
                AsyncMock(),
            ),
        ):
            result = await run_post_call_guards(
                ToolMessage(content="o", name="t", tool_call_id="c"),
                "t",
                "c",
                {},
                loop_guard=loop_guard,
                loop_verdict=pre_verdict,
                steering_token=None,
            )
        assert result.content == "o\n\nRound budget: Finalize work immediately. Stop exploring."

    @pytest.mark.asyncio
    async def test_loop_warn_without_hint_leaves_tool_message_untouched(self) -> None:
        pre_verdict = MagicMock()
        pre_verdict.action = LoopAction.WARN
        pre_verdict.backoff_hint = None
        post_verdict = MagicMock()
        post_verdict.action = LoopAction.ALLOW
        post_verdict.backoff_hint = None
        loop_guard = MagicMock()
        loop_guard.record_result.return_value = post_verdict
        with self._enter_patches(
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.post_call.check_tool_result_pii",
                return_value=(ToolMessage(content="o", name="t", tool_call_id="c"), "o"),
            ),
        ):
            result = await run_post_call_guards(
                ToolMessage(content="o", name="t", tool_call_id="c"),
                "t",
                "c",
                {},
                loop_guard=loop_guard,
                loop_verdict=pre_verdict,
                steering_token=None,
            )
        assert result.content == "o"

    @pytest.mark.asyncio
    async def test_steering_token_pending_activates(self) -> None:
        steering = MagicMock()
        steering.has_pending = True
        steering.activate = MagicMock()
        post_verdict = MagicMock()
        post_verdict.action = LoopAction.ALLOW
        loop_guard = MagicMock()
        loop_guard.record_result.return_value = post_verdict
        with self._enter_patches(
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.post_call.check_tool_result_pii",
                return_value=(
                    ToolMessage(content="o", name="t", tool_call_id="c"),
                    "o",
                ),
            ),
        ):
            msg = ToolMessage(content="o", name="t", tool_call_id="c")
            await run_post_call_guards(
                msg,
                "t",
                "c",
                {},
                loop_guard=loop_guard,
                loop_verdict=_allow_verdict(),
                steering_token=steering,
            )
        steering.activate.assert_called_once()

    @pytest.mark.asyncio
    async def test_completion_verification_tagging(self) -> None:
        post_verdict = MagicMock()
        post_verdict.action = LoopAction.ALLOW
        loop_guard = MagicMock()
        loop_guard.record_result.return_value = post_verdict
        call_record = CallRecord(tool_name="bash_code_execute_tool", args_hash="h", args={})
        with self._enter_patches(
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.post_call.check_tool_result_pii",
                return_value=(
                    ToolMessage(content="o", name="bash_code_execute_tool", tool_call_id="c"),
                    "o",
                ),
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.completion.completion_guard.verification.classify_verification",
                return_value=VerificationCategory.TEST,
            ),
        ):
            msg = ToolMessage(content="o", name="bash_code_execute_tool", tool_call_id="c")
            await run_post_call_guards(
                msg,
                "bash_code_execute_tool",
                "c",
                {},
                loop_guard=loop_guard,
                loop_verdict=_allow_verdict(),
                steering_token=None,
                call_record=call_record,
            )
        assert call_record.verification_type == VerificationCategory.TEST
        assert loop_guard.record_result.call_args.kwargs["record"] is call_record

    @pytest.mark.asyncio
    async def test_overlapping_calls_each_keep_their_own_verification_category(self) -> None:
        """A call that finishes after another one opened its record still tags its own."""
        guard = LoopGuard()
        guard.pre_check("bash_code_execute_tool", {"command": "pytest -q"})
        verifying = guard.latest_record()
        guard.pre_check("bash_code_execute_tool", {"command": "ls"})
        other = guard.latest_record()
        assert verifying is not None and other is not None
        with self._enter_patches(
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.post_call.check_tool_result_pii",
                return_value=(
                    ToolMessage(content="3 passed", name="bash_code_execute_tool", tool_call_id="c"),
                    "3 passed",
                ),
            ),
        ):
            await run_post_call_guards(
                ToolMessage(content="3 passed", name="bash_code_execute_tool", tool_call_id="c"),
                "bash_code_execute_tool",
                "c",
                {"command": "pytest -q"},
                loop_guard=guard,
                loop_verdict=_allow_verdict(),
                steering_token=None,
                call_record=verifying,
            )
        assert verifying.verification_type == VerificationCategory.TEST
        assert verifying.result_content == "3 passed"
        assert other.verification_type is None
        assert other.result_content == ""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("status", "content", "expected"),
        [
            ("error", "all good", SuccessLevel.FAILURE),
            (
                "success",
                "## fetch_pods\nRaises TimeoutError or ConnectionRefused when the cluster is down.",
                SuccessLevel.FULL_SUCCESS,
            ),
        ],
    )
    async def test_executor_status_decides_how_the_loop_guard_records_a_result(
        self, status: str, content: str, expected: SuccessLevel
    ) -> None:
        guard = LoopGuard()
        guard.pre_check("skill_select_tool", {"name": "k8s"})
        record = guard.latest_record()
        assert record is not None
        message = ToolMessage(content=content, name="skill_select_tool", tool_call_id="c", status=status)
        with self._enter_patches(
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.post_call.check_tool_result_pii",
                return_value=(message, content),
            ),
        ):
            await run_post_call_guards(
                message,
                "skill_select_tool",
                "c",
                {"name": "k8s"},
                loop_guard=guard,
                loop_verdict=_allow_verdict(),
                steering_token=None,
                call_record=record,
            )
        assert record.success_level == expected

    @pytest.mark.asyncio
    async def test_post_hook_blocked_replaces_result_and_emits_failure_event(
        self,
    ) -> None:
        """POST_TOOL_USE hook rejection replaces the result and emits a failure event."""
        post_verdict = MagicMock()
        post_verdict.action = LoopAction.ALLOW
        loop_guard = MagicMock()
        loop_guard.record_result.return_value = post_verdict
        mock_emit = AsyncMock()

        hook_result = MagicMock()
        hook_result.blocked = True
        hook_result.all_succeeded = False
        hook_result.reason = "Policy violation detected"
        hook_result.tool_call_id = "c1"
        hook_result.results = ()

        with self._enter_patches(
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.post_call.check_tool_result_pii",
                return_value=(
                    ToolMessage(content="o", name="t", tool_call_id="c"),
                    "o",
                ),
            ),
            patch(
                "myrm_agent_harness.agent.hooks.executor.fire_hook",
                new_callable=AsyncMock,
                return_value=hook_result,
            ),
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.post_call.emit_hook_failure_event",
                mock_emit,
            ),
        ):
            msg = ToolMessage(content="o", name="t", tool_call_id="c")
            result = await run_post_call_guards(
                msg,
                "t",
                "c",
                {},
                loop_guard=loop_guard,
                loop_verdict=_allow_verdict(),
                steering_token=None,
            )
        assert isinstance(result, ToolMessage)
        assert result.status == "error"
        mock_emit.assert_awaited_once()
        emitted = mock_emit.await_args.args
        assert emitted[0] == "t"
        assert emitted[1] is hook_result

    @pytest.mark.asyncio
    async def test_post_hook_blocked_records_metrics_counter(self) -> None:
        """POST_TOOL_USE hook rejection increments agent_hook_failures_total."""
        prometheus_client = pytest.importorskip("prometheus_client")
        registry = prometheus_client.REGISTRY

        from myrm_agent_harness.observability.metrics.registry import metrics_registry

        assert metrics_registry.enabled

        labels = {
            "agent_id": "base_agent",
            "tool_name": "t",
            "hook_event": "post_tool_use",
        }
        before = registry.get_sample_value("agent_hook_failures_total", labels) or 0.0

        post_verdict = MagicMock()
        post_verdict.action = LoopAction.ALLOW
        loop_guard = MagicMock()
        loop_guard.record_result.return_value = post_verdict

        hook_result = MagicMock()
        hook_result.blocked = True
        hook_result.all_succeeded = False
        hook_result.reason = "Policy violation detected"
        hook_result.tool_call_id = "c1"
        hook_result.results = ()

        with self._enter_patches(
            patch(
                "myrm_agent_harness.agent.middlewares.tooling._tool_guards.post_call.check_tool_result_pii",
                return_value=(
                    ToolMessage(content="o", name="t", tool_call_id="c"),
                    "o",
                ),
            ),
            patch(
                "myrm_agent_harness.agent.hooks.executor.fire_hook",
                new_callable=AsyncMock,
                return_value=hook_result,
            ),
            patch(
                "myrm_agent_harness.utils.runtime.progress_sink.get_tool_progress_sink",
                return_value=None,
            ),
        ):
            msg = ToolMessage(content="o", name="t", tool_call_id="c")
            await run_post_call_guards(
                msg,
                "t",
                "c",
                {},
                loop_guard=loop_guard,
                loop_verdict=_allow_verdict(),
                steering_token=None,
            )
        after = registry.get_sample_value("agent_hook_failures_total", labels) or 0.0
        assert after == before + 1.0
