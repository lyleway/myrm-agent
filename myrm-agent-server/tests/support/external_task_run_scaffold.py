"""The scenario builders of the external task run tests: the constants a run is given, the surroundings whose user
configs and pool builder the run is served through, the stand-in for the approval pipeline, the event helpers a
scripted turn plays, and ``run_task``.

The fixtures that wire ``Surroundings`` into the run live with the tests that use them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace

from myrm_agent_harness.toolkits.acp.types import PermissionRequest, PermissionVerdict, RuntimeEvent, RuntimeEventType
from myrm_agent_harness.toolkits.kanban.types import KanbanTask, TaskExecutionResult

from app.core.kanban.adapters.sqlalchemy_store import SqlAlchemyKanbanStore
from app.services.approvals.external_agent_permission import NO_ANSWER_MESSAGE
from app.services.kanban.task_runner.external import run as run_module
from tests.support.scripted_delegation import ScriptedPool, scripted_event

WORKSPACE = "/work/repo"
QUERY = "Fix the login bug"
DENY_DELEGATION = {"permissions": {"invoke_external_agent": "deny"}}


@dataclass
class Surroundings:
    """What the run was given by its surroundings, and what it asked of them."""

    configs: SimpleNamespace
    pools_built: list[dict[str, object]] = field(default_factory=list)
    pool: ScriptedPool | None = None

    def serve(self, pool: ScriptedPool) -> ScriptedPool:
        self.pool = pool
        return pool


def text_event(content: str) -> RuntimeEvent:
    return scripted_event(RuntimeEventType.TEXT_DELTA, content=content)


def tool_events(call_id: str, name: str, summary: str) -> list[RuntimeEvent]:
    return [
        scripted_event(RuntimeEventType.TOOL_START, tool_call_id=call_id, tool_name=name, summary=summary),
        scripted_event(RuntimeEventType.TOOL_RESULT, tool_call_id=call_id, output="ok"),
    ]


def usage_event(input_tokens: int, output_tokens: int) -> RuntimeEvent:
    return scripted_event(RuntimeEventType.USAGE_UPDATE, input_tokens=input_tokens, output_tokens=output_tokens)


async def run_task(
    store: SqlAlchemyKanbanStore,
    task: KanbanTask,
    *,
    workspace_root: str | None = WORKSPACE,
    extra_roots: tuple[str, ...] = (),
) -> TaskExecutionResult:
    return await run_module.run_on_external_agent(store, task, QUERY, workspace_root=workspace_root, extra_roots=extra_roots)


class NobodyAnswers:
    """Stands in for the approval pipeline: every request goes unanswered, and who asked is recorded."""

    created: list[dict[str, object]] = []

    def __init__(self, **fields: object) -> None:
        self.created.append(fields)

    async def decide(self, request: PermissionRequest) -> PermissionVerdict:
        return PermissionVerdict(allowed=False, message=NO_ANSWER_MESSAGE)
