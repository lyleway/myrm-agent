"""Dispatcher verification-fault handling: no worker re-dispatch, semantic-only bounded retry, stale snapshot guard.

[INPUT]
- myrm_agent_harness.toolkits.kanban.dispatcher::KanbanDispatcher (POS: outcome pipeline under test)
- myrm_agent_harness.toolkits.kanban.stores::InMemoryKanbanStore (POS: reference store)
- myrm_agent_harness.toolkits.kanban.types::VerificationOutcome, VerificationResult (POS: outcome/result types)

[OUTPUT]
Pins that judge timeout / exception / invalid verdict preserve the worker result and block for HUMAN review without
re-dispatching the worker, that the judge retry is bounded, that a judge-unavailable retry can recover to completion,
and that any task rewrite/cancel/reassign/requeue during verification aborts stale writeback.

[POS]
tests/toolkits/kanban/test_dispatcher_verification_recovery.py
"""

from __future__ import annotations

import asyncio

import pytest

from myrm_agent_harness.toolkits.kanban import dispatcher_verification
from myrm_agent_harness.toolkits.kanban.dispatcher import KanbanDispatcher
from myrm_agent_harness.toolkits.kanban.stores import InMemoryKanbanStore
from myrm_agent_harness.toolkits.kanban.types import (
    BlockKind,
    BoardSettings,
    KanbanBoard,
    KanbanTask,
    TaskEventKind,
    TaskRunOutcome,
    TaskStatus,
    VerificationOutcome,
    VerificationResult,
)


class _RecordingRunner:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def run(self, task: KanbanTask) -> tuple[bool, str]:
        self.calls.append(task.task_id)
        return True, "worker result"


def _board() -> KanbanBoard:
    return KanbanBoard(
        board_id="b1",
        name="Test",
        settings=BoardSettings(
            max_concurrent_tasks=3,
            heartbeat_interval_seconds=1,
            zombie_timeout_seconds=60,
            auto_block_after_consecutive_failures=3,
        ),
    )


async def _running_task(store: InMemoryKanbanStore) -> tuple[KanbanTask, str]:
    await store.save_board(_board())
    task = KanbanTask(
        task_id="t1",
        board_id="b1",
        title="Test",
        status=TaskStatus.READY,
        max_retries=3,
    )
    await store.save_task(task)
    assert await store.claim_task("t1", "w1")
    run = await store.create_run("t1", "w1")
    current = await store.get_task("t1")
    assert current is not None
    return current, run.run_id


class _ScriptedVerifier:
    def __init__(self, outcomes: list[VerificationResult | Exception]) -> None:
        self.outcomes = outcomes
        self.calls = 0

    async def verify(self, task: KanbanTask, result: str) -> VerificationResult:
        self.calls += 1
        item = self.outcomes[min(self.calls - 1, len(self.outcomes) - 1)]
        if isinstance(item, Exception):
            raise item
        return item


def _unavailable(reason: str = "Invalid judge verdict") -> VerificationResult:
    return VerificationResult(
        passed=False,
        outcome=VerificationOutcome.JUDGE_UNAVAILABLE,
        reason=reason,
        error_logs="judge fault",
        retryable=True,
    )


@pytest.mark.asyncio
async def test_exception_preserves_result_and_blocks_human_without_worker_redispatch() -> None:
    store = InMemoryKanbanStore()
    _task, run_id = await _running_task(store)
    verifier = _ScriptedVerifier([RuntimeError("judge crashed")])
    runner = _RecordingRunner()
    dispatcher = KanbanDispatcher(store, runner, _board(), verifier=verifier)

    await dispatcher._handle_success("t1", "worker result", run_id)

    final = await store.get_task("t1")
    assert final is not None
    assert final.status == TaskStatus.BLOCKED
    assert final.result == "worker result"
    assert final.retry_count == 0
    assert final.consecutive_failures == 0
    assert runner.calls == []
    assert verifier.calls == 1 + dispatcher_verification.VERIFICATION_JUDGE_RETRY_LIMIT
    record = final.metadata.get("verification")
    assert isinstance(record, dict)
    assert record["outcome"] == "judge_unavailable"
    assert record["judge_fault"] is True
    assert record["attempts"] == verifier.calls

    runs = await store.list_runs("t1")
    assert runs[-1].outcome == TaskRunOutcome.BLOCKED
    events = await store.list_events("t1")
    assert any(e.kind == TaskEventKind.VERIFICATION_FAILED for e in events)


@pytest.mark.asyncio
async def test_invalid_verdict_preserves_result_and_does_not_rerun_worker() -> None:
    store = InMemoryKanbanStore()
    _task, run_id = await _running_task(store)
    verifier = _ScriptedVerifier([_unavailable("Invalid judge verdict: NaN")])
    runner = _RecordingRunner()
    dispatcher = KanbanDispatcher(store, runner, _board(), verifier=verifier)

    await dispatcher._handle_success("t1", "worker done", run_id)

    final = await store.get_task("t1")
    assert final is not None
    assert final.status == TaskStatus.BLOCKED
    assert final.result == "worker done"
    assert final.retry_count == 0
    assert runner.calls == []
    assert verifier.calls == 1 + dispatcher_verification.VERIFICATION_JUDGE_RETRY_LIMIT


@pytest.mark.asyncio
async def test_timeout_is_bounded_and_blocks_for_human_without_worker_redispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    store = InMemoryKanbanStore()
    _task, run_id = await _running_task(store)
    calls = 0

    class _SlowVerifier:
        async def verify(self, task: KanbanTask, result: str) -> VerificationResult:
            nonlocal calls
            calls += 1
            await asyncio.sleep(5)
            return VerificationResult(passed=True)

    monkeypatch.setattr(dispatcher_verification, "VERIFICATION_TIMEOUT_SECONDS", 0.01)
    monkeypatch.setattr(dispatcher_verification, "VERIFICATION_JUDGE_RETRY_DELAY_SECONDS", 0.0)
    monkeypatch.setattr(dispatcher_verification, "VERIFICATION_JUDGE_RETRY_LIMIT", 1)
    runner = _RecordingRunner()
    dispatcher = KanbanDispatcher(store, runner, _board(), verifier=_SlowVerifier())

    await dispatcher._handle_success("t1", "worker done", run_id)

    final = await store.get_task("t1")
    assert final is not None
    assert final.status == TaskStatus.BLOCKED
    assert final.result == "worker done"
    assert final.retry_count == 0
    assert runner.calls == []
    assert calls == 2


@pytest.mark.asyncio
async def test_unavailable_then_judge_success_completes_without_redispatching_worker() -> None:
    store = InMemoryKanbanStore()
    _task, run_id = await _running_task(store)
    passed = VerificationResult(
        passed=True,
        outcome=VerificationOutcome.PASSED,
        reason="ok",
        evidence=[{"condition": "semantic: x", "passed": True, "kind": "semantic"}],
    )
    verifier = _ScriptedVerifier([_unavailable(), passed])
    runner = _RecordingRunner()
    dispatcher = KanbanDispatcher(store, runner, _board(), verifier=verifier)

    await dispatcher._handle_success("t1", "worker result", run_id)

    final = await store.get_task("t1")
    assert final is not None
    assert final.status == TaskStatus.COMPLETED
    assert final.result == "worker result"
    assert final.retry_count == 0
    assert runner.calls == []
    assert verifier.calls == 2
    record = final.metadata.get("verification")
    assert isinstance(record, dict)
    assert record["outcome"] == "passed"
    assert record["attempts"] == 2
    assert record["judge_fault"] is True
    assert record["evidence"] == passed.evidence


@pytest.mark.asyncio
async def test_unconfigured_verification_completes_and_records_outcome() -> None:
    store = InMemoryKanbanStore()
    _task, run_id = await _running_task(store)
    verifier = _ScriptedVerifier([VerificationResult(passed=True, outcome=VerificationOutcome.UNCONFIGURED)])
    runner = _RecordingRunner()
    dispatcher = KanbanDispatcher(store, runner, _board(), verifier=verifier)

    await dispatcher._handle_success("t1", "worker result", run_id)

    final = await store.get_task("t1")
    assert final is not None
    assert final.status == TaskStatus.COMPLETED
    assert runner.calls == []
    record = final.metadata.get("verification")
    assert isinstance(record, dict)
    assert record["outcome"] == "unconfigured"


@pytest.mark.asyncio
async def test_quality_failure_keeps_worker_retry_pipeline() -> None:
    store = InMemoryKanbanStore()
    _task, run_id = await _running_task(store)
    verifier = _ScriptedVerifier(
        [
            VerificationResult(
                passed=False,
                outcome=VerificationOutcome.QUALITY_FAILED,
                reason="criteria not met",
                retryable=False,
            )
        ]
    )
    runner = _RecordingRunner()
    dispatcher = KanbanDispatcher(store, runner, _board(), verifier=verifier)

    await dispatcher._handle_success("t1", "worker result", run_id)

    final = await store.get_task("t1")
    assert final is not None
    assert final.status == TaskStatus.READY
    assert final.retry_count == 1
    assert final.error == "criteria not met"
    assert runner.calls == []
    record = final.metadata.get("verification")
    assert isinstance(record, dict)
    assert record["outcome"] == "quality_failed"


@pytest.mark.asyncio
async def test_unavailable_then_real_quality_failure_uses_worker_retry_pipeline() -> None:
    store = InMemoryKanbanStore()
    _task, run_id = await _running_task(store)
    verifier = _ScriptedVerifier(
        [
            _unavailable(),
            VerificationResult(
                passed=False,
                outcome=VerificationOutcome.QUALITY_FAILED,
                reason="criteria not met",
                retryable=False,
            ),
        ]
    )
    runner = _RecordingRunner()
    dispatcher = KanbanDispatcher(store, runner, _board(), verifier=verifier)

    await dispatcher._handle_success("t1", "worker result", run_id)

    final = await store.get_task("t1")
    assert final is not None
    assert final.status == TaskStatus.READY
    assert final.retry_count == 1
    assert final.error == "criteria not met"
    assert runner.calls == []
    assert verifier.calls == 2
    record = final.metadata.get("verification")
    assert isinstance(record, dict)
    assert record["outcome"] == "quality_failed"
    assert record["attempts"] == 2
    assert record["judge_fault"] is True


@pytest.mark.asyncio
async def test_title_edit_during_verification_is_preserved_and_task_completes() -> None:
    store = InMemoryKanbanStore()
    _task, run_id = await _running_task(store)

    class _TitleEditingVerifier:
        async def verify(self, task: KanbanTask, result: str) -> VerificationResult:
            current = await store.get_task("t1")
            assert current is not None
            current.title = "Edited while verifying"
            await store.save_task(current)
            return VerificationResult(passed=True, outcome=VerificationOutcome.PASSED, reason="ok")

    runner = _RecordingRunner()
    dispatcher = KanbanDispatcher(store, runner, _board(), verifier=_TitleEditingVerifier())

    await dispatcher._handle_success("t1", "worker result", run_id)

    final = await store.get_task("t1")
    assert final is not None
    assert final.status == TaskStatus.COMPLETED
    assert final.title == "Edited while verifying"
    assert final.result == "worker result"
    assert runner.calls == []
    runs = await store.list_runs("t1")
    assert runs[-1].outcome == TaskRunOutcome.COMPLETED


@pytest.mark.asyncio
@pytest.mark.parametrize("mutation", ["cancel", "rewrite", "reassign", "requeue"])
async def test_stale_snapshot_during_verification_aborts_writeback(mutation: str) -> None:
    store = InMemoryKanbanStore()
    _task, run_id = await _running_task(store)
    mutated = False

    class _MutatingVerifier:
        def __init__(self) -> None:
            self.calls = 0

        async def verify(self, task: KanbanTask, result: str) -> VerificationResult:
            nonlocal mutated
            self.calls += 1
            if not mutated:
                mutated = True
                current = await store.get_task("t1")
                assert current is not None
                if mutation == "cancel":
                    current.status = TaskStatus.ARCHIVED
                elif mutation == "rewrite":
                    current.result = "rewritten by user"
                elif mutation == "reassign":
                    current.agent_id = "other-agent"
                else:
                    runs = await store.list_runs("t1")
                    await store.complete_run(runs[-1].run_id, TaskRunOutcome.RECLAIMED, error="requeued")
                    current.status = TaskStatus.READY
                await store.save_task(current)
            return _unavailable()

    verifier = _MutatingVerifier()
    runner = _RecordingRunner()
    dispatcher = KanbanDispatcher(store, runner, _board(), verifier=verifier)

    await dispatcher._handle_success("t1", "worker result", run_id)

    final = await store.get_task("t1")
    assert final is not None
    assert "verification" not in final.metadata
    assert runner.calls == []
    runs = await store.list_runs("t1")
    if mutation == "cancel":
        assert final.status == TaskStatus.ARCHIVED
        assert final.result == ""
        assert runs[-1].outcome == TaskRunOutcome.RECLAIMED
    elif mutation == "rewrite":
        assert final.status == TaskStatus.BLOCKED
        assert final.block_kind == BlockKind.HUMAN
        assert final.result == "rewritten by user"
        assert runs[-1].outcome == TaskRunOutcome.RECLAIMED
    elif mutation == "reassign":
        assert final.status == TaskStatus.BLOCKED
        assert final.block_kind == BlockKind.HUMAN
        assert final.agent_id == "other-agent"
        assert final.result == ""
        assert runs[-1].outcome == TaskRunOutcome.RECLAIMED
    else:
        assert final.status == TaskStatus.READY
        assert final.result == ""
        assert runs[-1].outcome == TaskRunOutcome.RECLAIMED
    # Mutation happened during the first verify call and was detected before a second attempt.
    assert verifier.calls == 1
