"""Heartbeat stays active while completion verification finalizes the outcome.

[INPUT]
- myrm_agent_harness.toolkits.kanban.dispatcher::KanbanDispatcher (POS: dispatcher with verification + heartbeat lifecycle)
- myrm_agent_harness.toolkits.kanban.stores::InMemoryKanbanStore (POS: reference store observing heartbeat writes)

[OUTPUT]
Pins that the per-task heartbeat keeps refreshing during ``_handle_success`` verification (so a long judge retry chain
is not zombie-reclaimed into a worker re-dispatch) and is cancelled cleanly once the outcome handler returns.

[POS]
tests/toolkits/kanban/test_dispatcher_verification_heartbeat.py
"""

from __future__ import annotations

import asyncio

import pytest

from myrm_agent_harness.toolkits.kanban.dispatcher import KanbanDispatcher
from myrm_agent_harness.toolkits.kanban.stores import InMemoryKanbanStore
from myrm_agent_harness.toolkits.kanban.types import (
    BoardSettings,
    KanbanBoard,
    KanbanTask,
    TaskRunOutcome,
    TaskStatus,
    VerificationOutcome,
    VerificationResult,
)


class _RecordingRunner:
    async def run(self, task: KanbanTask) -> tuple[bool, str]:
        return True, "worker result"


class _ObservingStore(InMemoryKanbanStore):
    def __init__(self) -> None:
        super().__init__()
        self.heartbeat_count = 0
        self.heartbeat_seen = asyncio.Event()

    async def update_heartbeat(self, task_id: str, *, note: str | None = None) -> None:
        await super().update_heartbeat(task_id, note=note)
        self.heartbeat_count += 1
        self.heartbeat_seen.set()


class _WaitingVerifier:
    def __init__(self, store: _ObservingStore) -> None:
        self._store = store
        self.heartbeats_during_verify = 0

    async def verify(self, task: KanbanTask, result: str) -> VerificationResult:
        await asyncio.wait_for(self._store.heartbeat_seen.wait(), timeout=2.0)
        self.heartbeats_during_verify = self._store.heartbeat_count
        return VerificationResult(passed=True, outcome=VerificationOutcome.PASSED, reason="ok")


@pytest.mark.asyncio
async def test_heartbeat_keeps_refreshing_during_verification_and_stops_cleanly() -> None:
    store = _ObservingStore()
    board = KanbanBoard(
        board_id="b1",
        name="Heartbeat",
        settings=BoardSettings(
            max_concurrent_tasks=1,
            heartbeat_interval_seconds=1,
            zombie_timeout_seconds=60,
            auto_block_after_consecutive_failures=3,
        ),
    )
    await store.save_board(board)
    task = KanbanTask(
        task_id="t1",
        board_id="b1",
        title="Verified task",
        status=TaskStatus.READY,
        metadata={"completion_criteria": [{"type": "semantic", "criteria": "done"}]},
    )
    await store.save_task(task)
    assert await store.claim_task("t1", "w1")
    verifier = _WaitingVerifier(store)
    dispatcher = KanbanDispatcher(store, _RecordingRunner(), board, verifier=verifier)

    await dispatcher._execute_task_inner("t1")

    assert verifier.heartbeats_during_verify >= 1
    final = await store.get_task("t1")
    assert final is not None
    assert final.status == TaskStatus.COMPLETED
    runs = await store.list_runs("t1")
    assert runs[-1].outcome == TaskRunOutcome.COMPLETED

    lingering = [
        active
        for active in asyncio.all_tasks()
        if not active.done() and active.get_name().startswith("kanban-hb-")
    ]
    assert not lingering
