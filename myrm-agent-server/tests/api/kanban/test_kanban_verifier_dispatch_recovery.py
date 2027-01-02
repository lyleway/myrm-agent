"""Dispatcher verification-recovery loop wired to the real strict KanbanCompletionVerifier.

[INPUT]
- app.core.kanban.verifier::KanbanCompletionVerifier (POS: real server verifier)
- myrm_agent_harness.toolkits.kanban.dispatcher_verification::run_verification_with_recovery (POS: dispatcher retry loop)
- myrm_agent_harness.toolkits.kanban.stores::InMemoryKanbanStore (POS: reference store)

[OUTPUT]
Pins that a judge-unavailable retry reuses the passed ShellCriterion result (no shell re-run) while retrying the
semantic judge and records both evidence entries, that a new worker run re-runs shell criteria, that long shell
criteria survive the judge timeout budget, and that the LLM judge call itself times out as judge-unavailable.

[POS]
tests/api/kanban/test_kanban_verifier_dispatch_recovery.py
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from myrm_agent_harness.agent.goals.verification.base import VerificationResult as CriterionResult
from myrm_agent_harness.toolkits.kanban import dispatcher_verification
from myrm_agent_harness.toolkits.kanban.dispatcher_verification import run_verification_with_recovery
from myrm_agent_harness.toolkits.kanban.stores import InMemoryKanbanStore
from myrm_agent_harness.toolkits.kanban.types import (
    BoardSettings,
    KanbanBoard,
    KanbanTask,
    TaskStatus,
)

from app.core.kanban.verifier import KanbanCompletionVerifier
from tests.api.kanban._kanban_verifier_support import make_task as _make_task


def _llm(content: str) -> MagicMock:
    llm = MagicMock()
    response = MagicMock()
    response.content = content
    llm.ainvoke = AsyncMock(return_value=response)
    return llm


async def _running_task(
    store: InMemoryKanbanStore,
    *,
    criteria: list[dict[str, object]] | None = None,
) -> tuple[KanbanTask, str]:
    board = KanbanBoard(
        board_id="b1",
        name="Recovery",
        settings=BoardSettings(max_concurrent_tasks=2, heartbeat_interval_seconds=1, zombie_timeout_seconds=60),
    )
    await store.save_board(board)
    task = KanbanTask(
        task_id="t1",
        board_id="b1",
        title="Recovery",
        status=TaskStatus.READY,
        metadata={
            "completion_criteria": criteria
            if criteria is not None
            else [
                {"type": "shell", "command": "test -f out.txt"},
                {"type": "semantic", "criteria": "output is complete"},
            ]
        },
    )
    await store.save_task(task)
    assert await store.claim_task("t1", "w1")
    run = await store.create_run("t1", "w1")
    current = await store.get_task("t1")
    assert current is not None
    return current, run.run_id


@pytest.mark.asyncio
@patch("app.services.agent.platform_config.load_platform_llm", new_callable=AsyncMock)
@patch("app.core.kanban.verifier.ShellCriterion")
async def test_dispatcher_retry_retries_only_semantic_and_reuses_shell(
    mock_shell_cls: MagicMock,
    mock_load_llm: AsyncMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(dispatcher_verification, "VERIFICATION_JUDGE_RETRY_DELAY_SECONDS", 0.0)
    store = InMemoryKanbanStore()
    current, run_id = await _running_task(store)

    shell_instance = AsyncMock()
    shell_instance.verify.return_value = CriterionResult(passed=True)
    mock_shell_cls.return_value = shell_instance
    first = MagicMock()
    first.content = '{"done": "true", "reason": "wrong type"}'
    second = MagicMock()
    second.content = '{"done": true, "reason": "all criteria met"}'
    llm = MagicMock()
    llm.ainvoke = AsyncMock(side_effect=[first, second])
    mock_load_llm.return_value = llm

    verifier = KanbanCompletionVerifier()
    loop = await run_verification_with_recovery(store, verifier, current, "done", run_id)

    assert loop.stale is False
    assert loop.attempts == 2
    assert loop.judge_fault is True
    assert loop.result.passed is True
    assert loop.result.outcome.value == "passed"
    assert shell_instance.verify.await_count == 1
    assert llm.ainvoke.await_count == 2
    assert {item["kind"] for item in loop.result.evidence} == {"shell", "semantic"}
    assert all(item["passed"] is True for item in loop.result.evidence)


@pytest.mark.asyncio
@patch("app.services.agent.platform_config.load_platform_llm", new_callable=AsyncMock)
@patch("app.core.kanban.verifier.ShellCriterion")
async def test_new_worker_run_reruns_shell_instead_of_reusing_prior_run(
    mock_shell_cls: MagicMock,
    mock_load_llm: AsyncMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(dispatcher_verification, "VERIFICATION_JUDGE_RETRY_DELAY_SECONDS", 0.0)
    store = InMemoryKanbanStore()
    current, run_id = await _running_task(store)
    shell_instance = AsyncMock()
    shell_instance.verify.side_effect = [
        CriterionResult(passed=True),
        CriterionResult(
            passed=False,
            reason="shell failed after worker edit",
            error_logs="exit 1",
            fault_kind="CODE_DEFECT_FAILURE",
        ),
    ]
    mock_shell_cls.return_value = shell_instance
    mock_load_llm.return_value = _llm('{"done": false, "reason": "summary incomplete"}')

    verifier = KanbanCompletionVerifier()
    first = await run_verification_with_recovery(store, verifier, current, "first run", run_id)
    second = await run_verification_with_recovery(store, verifier, current, "second run", run_id)

    assert first.result.outcome.value == "quality_failed"
    assert first.result.reason == "summary incomplete"
    assert second.result.outcome.value == "quality_failed"
    assert "Shell verification failed" in (second.result.reason or "")
    assert shell_instance.verify.await_count == 2
    assert mock_load_llm.return_value.ainvoke.await_count == 1


@pytest.mark.asyncio
@patch("app.services.agent.platform_config.load_platform_llm", new_callable=AsyncMock)
@patch("app.core.kanban.verifier.ShellCriterion")
async def test_long_shell_within_own_timeout_survives_small_judge_timeout(
    mock_shell_cls: MagicMock,
    mock_load_llm: AsyncMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(dispatcher_verification, "VERIFICATION_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(dispatcher_verification, "VERIFICATION_JUDGE_RETRY_DELAY_SECONDS", 0.0)
    store = InMemoryKanbanStore()
    current, run_id = await _running_task(
        store,
        criteria=[
            {"type": "shell", "command": "slow pytest", "timeout_seconds": 5},
            {"type": "semantic", "criteria": "output is complete"},
        ],
    )
    shell_instance = AsyncMock()

    async def _slow_pass() -> CriterionResult:
        await asyncio.sleep(0.15)
        return CriterionResult(passed=True)

    shell_instance.verify.side_effect = _slow_pass
    mock_shell_cls.return_value = shell_instance
    mock_load_llm.return_value = _llm('{"done": true, "reason": "all criteria met"}')

    loop = await run_verification_with_recovery(store, KanbanCompletionVerifier(), current, "done", run_id)

    assert loop.result.passed is True
    assert loop.attempts == 1
    assert loop.judge_fault is False
    assert "timed out" not in (loop.result.reason or "").lower()
    shell_instance.verify.assert_awaited_once()
    assert mock_shell_cls.call_args.kwargs["timeout_seconds"] == 5


@pytest.mark.asyncio
@patch("app.services.agent.platform_config.load_platform_llm", new_callable=AsyncMock)
async def test_llm_judge_timeout_is_judge_unavailable(
    mock_load_llm: AsyncMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(dispatcher_verification, "VERIFICATION_TIMEOUT_SECONDS", 0.05)
    slow_llm = MagicMock()

    async def _slow_invoke(_messages: object) -> MagicMock:
        await asyncio.sleep(5)
        return MagicMock()

    slow_llm.ainvoke = AsyncMock(side_effect=_slow_invoke)
    mock_load_llm.return_value = slow_llm

    result = await KanbanCompletionVerifier().verify(_make_task("check completion"), "done")

    assert result.passed is False
    assert result.outcome.value == "judge_unavailable"
    assert result.retryable is True
    assert "timed out" in (result.reason or "").lower()
    assert "exceeded" in (result.error_logs or "").lower()
