"""A real agent turn over a scripted model, for tests of what a turn does to a chat's plan.

[INPUT]
- myrm_agent_harness.agent.skill_agent::SkillAgent (POS: the agent a chat turn runs, assembled the way production assembles it)
- app.schemas.streaming::SSEEnvelope (POS: how the stream loop serializes each event before the collector reads it)
- app.services.agent.streaming_support.stream_collector::StreamContentCollector (POS: builds the extra_data a message is saved with)

[OUTPUT]
- PlanTurnModel: answers from a script, then repeats its last answer, and counts the calls it was asked
- write_plan_call: the model's ``todo_write`` call for a list of ``(id, content, status)``
- write_file_call: the model's ``file_write_tool`` call for a note, the work the completion check holds to the plan
- run_turn: runs one turn in a workspace and returns what the collector saves for the message

[POS]
Only the model is scripted: the agent loop, the middleware stack, the real ``todo_write`` tool, the stream serialization and
the collector are real. A test that hands the collector a ``plan_update`` event cannot see whether a live turn ever
produces one, and a test that seeds a message by hand cannot see what the collector really saves.
"""

from __future__ import annotations

from pathlib import Path

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.messages.tool import tool_call
from langchain_core.outputs import ChatGeneration, ChatResult
from myrm_agent_harness.agent.security.types import PermissionAction, PermissionRule, SecurityConfig
from myrm_agent_harness.agent.skill_agent import SkillAgent, wait_all_background_tasks
from myrm_agent_harness.agent.types import AgentRuntimeConfig, WorkspaceBinding
from myrm_agent_harness.backends.skills.local import LocalSkillBackend

from app.schemas.streaming import SSEEnvelope
from app.services.agent.streaming_support.stream_collector import StreamContentCollector

FINISHED = AIMessage(content="finished")


class PlanTurnModel(BaseChatModel):
    """Answers from ``script`` in order, then repeats the last answer; ``calls`` counts the prompts it was asked."""

    script: list[AIMessage]
    calls: int = 0

    @property
    def _llm_type(self) -> str:
        return "plan-turn-script"

    def bind_tools(self, tools: object, **kwargs: object) -> PlanTurnModel:
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: object = None,
        **kwargs: object,
    ) -> ChatResult:
        answer = self.script[min(self.calls, len(self.script) - 1)]
        self.calls += 1
        return ChatResult(generations=[ChatGeneration(message=answer)])


def write_plan_call(call_id: str, todos: list[tuple[str, str, str]]) -> AIMessage:
    """The model asks ``todo_write`` for a plan of ``(id, content, status)`` items."""
    items = [{"id": item_id, "content": content, "status": status} for item_id, content, status in todos]
    return AIMessage(content="", tool_calls=[tool_call(name="todo_write", args={"todos": items}, id=call_id)])


def write_file_call(call_id: str, path: str) -> AIMessage:
    """The model asks ``file_write_tool`` for a note at ``path``."""
    return AIMessage(
        content="", tool_calls=[tool_call(name="file_write_tool", args={"path": path, "content": "done"}, id=call_id)]
    )


async def run_turn(tmp_path: Path, workspace: Path, chat_id: str, model: PlanTurnModel, *, planning: bool) -> dict[str, object]:
    """What the collector saves for a turn that runs in ``workspace``; the agent loads ``todo_write`` for ``planning`` or for a plan file there."""
    skills = tmp_path / "skills"
    skills.mkdir(exist_ok=True)
    agent = SkillAgent(
        llm=model,
        skill_backend=LocalSkillBackend(skills),
        tools=[],
        enable_planning=planning,
        task_workspace_root=str(workspace),
        enable_memory_auto_extraction=False,
        enable_shell_tools=False,
        config=AgentRuntimeConfig(
            security_config=SecurityConfig(ruleset=(PermissionRule("*", "*", PermissionAction.ALLOW),), yolo_mode_enabled=True)
        ),
    )
    context: dict[str, object] = {
        "workspaces_storage_root": str(tmp_path / "workspaces"),
        "session_id": chat_id,
        "chat_id": chat_id,
        # The directory the middleware stack reads the plan file from is the one ``todo_write`` writes it to.
        "workspace_binding": WorkspaceBinding(mode="chat", root_path=str(workspace), chat_id=chat_id),
    }
    collector = StreamContentCollector()
    try:
        async for event in agent.run("do it", context=context):
            collector.feed_sse(SSEEnvelope.from_any(event).to_sse_chunk())
        await wait_all_background_tasks()
    finally:
        await agent.close()
    return collector.extra_data or {}
