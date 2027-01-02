"""Outer verification timeout budget adds configured shell criterion timeouts.

[INPUT]
- myrm_agent_harness.toolkits.kanban.dispatcher_verification::verification_timeout_seconds (POS: outer budget helper)
- myrm_agent_harness.toolkits.kanban.types::KanbanTask (POS: task carrying completion_criteria metadata)

[OUTPUT]
Pins that shell criteria add their own ``timeout_seconds`` (default 60) on top of the judge timeout while semantic-only
or unconfigured tasks keep the base judge timeout.

[POS]
tests/toolkits/kanban/test_dispatcher_verification_timeout.py
"""

from __future__ import annotations

from myrm_agent_harness.toolkits.kanban import dispatcher_verification
from myrm_agent_harness.toolkits.kanban.types import KanbanTask


def test_verification_timeout_budget_adds_configured_shell_timeouts() -> None:
    shell_task = KanbanTask(
        task_id="t1",
        board_id="b1",
        title="Budget",
        metadata={
            "completion_criteria": [
                {"type": "shell", "command": "pytest"},
                {"type": "shell", "command": "slow", "timeout_seconds": 120},
                {"type": "semantic", "criteria": "all green"},
            ]
        },
    )
    semantic_task = KanbanTask(
        task_id="t2",
        board_id="b1",
        title="Semantic",
        metadata={"completion_criteria": "all green"},
    )

    assert dispatcher_verification.verification_timeout_seconds(shell_task) == (
        dispatcher_verification.VERIFICATION_TIMEOUT_SECONDS + 60.0 + 120.0
    )
    assert dispatcher_verification.verification_timeout_seconds(semantic_task) == (
        dispatcher_verification.VERIFICATION_TIMEOUT_SECONDS
    )
