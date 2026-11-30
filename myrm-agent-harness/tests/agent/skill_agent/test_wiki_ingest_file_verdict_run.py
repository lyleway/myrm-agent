"""A wiki ingestion of a path is judged as a file read through the whole SkillAgent chain.

A scripted model asks ``wiki_ingest_tool`` for one source; the real SkillAgent, its middleware stack, the permission
engine and the real tool judge and run the call. A file in the agent's allowed root is ingested without a card, a file
outside every zone waits for the user and a file in a forbidden folder is refused outright: what ``file_read_tool``
gives the same path. A text keeps the verdict of its own permission.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage

from myrm_agent_harness.agent.meta_tools.mount_policy import FileAccessMode
from myrm_agent_harness.agent.security.approval_reason import ApprovalReasonCode
from myrm_agent_harness.agent.skill_agent import SkillAgent
from myrm_agent_harness.agent.types import AgentRuntimeConfig
from myrm_agent_harness.core.events.types import AgentEventType
from myrm_agent_harness.core.security.types import SecurityConfig
from myrm_agent_harness.toolkits.wiki.pipeline.raw_gate.types import RawPublishResult
from tests.support.shipped_graph import ScriptedModel
from tests.support.wiki_ingest_probes import record_compile_queue, record_raw_gate_results

_TEXT = "The Harbor Lantern Festival added a night market in 2024."


@dataclass(frozen=True, slots=True)
class Turn:
    """What one turn produced: its stream events and the answer the model was sent for the ingest call."""

    events: list[dict[str, object]]
    tool_answer: str

    @property
    def approval_requests(self) -> list[dict[str, object]]:
        """The action requests of every tool approval card the turn raised."""
        requests: list[dict[str, object]] = []
        for event in self.events:
            data = event.get("data")
            if event.get("type") == AgentEventType.TOOL_APPROVAL_REQUEST.value and isinstance(data, dict):
                raised = data.get("actionRequests")
                if isinstance(raised, list):
                    requests.extend(request for request in raised if isinstance(request, dict))
        return requests


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """The agent's allowed root; its vault and workspaces lie below it."""
    area = tmp_path / "agent"
    area.mkdir()
    return area


@pytest.fixture
def publications(monkeypatch: pytest.MonkeyPatch) -> list[RawPublishResult]:
    """Every answer the raw gate gave the ingest tool, in call order."""
    return record_raw_gate_results(monkeypatch)


@pytest.fixture
def queued_files(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """The raw files handed to the compile queue."""
    return record_compile_queue(monkeypatch)


@pytest.fixture
def ingest(home: Path) -> Callable[[str], Awaitable[Turn]]:
    """One turn in which the model asks to ingest one source, then answers."""

    async def _ingest(source: str) -> Turn:
        call = {"id": "ingest-1", "name": "wiki_ingest_tool", "args": {"source": source}}
        model = ScriptedModel(script=[AIMessage(content="", tool_calls=[call]), AIMessage(content="done")])
        agent = SkillAgent(
            llm=model,
            wiki_base_dir=home / "vault",
            enable_memory_auto_extraction=False,
            enable_shell_tools=False,
            file_access_mode=FileAccessMode.NONE,
            config=AgentRuntimeConfig(security_config=SecurityConfig.workspace(allowed_roots=(str(home),))),
        )
        context: dict[str, object] = {
            "chat_id": "wiki-ingest-verdict",
            "session_id": "chat_wiki_ingest_verdict",
            "workspaces_storage_root": str(home / "workspaces"),
        }
        try:
            events = [
                event async for event in agent.run("ingest it", message_id="wiki-ingest-verdict-1", context=context)
            ]
        finally:
            await agent.close()
        answers = [text for kind, text in model.calls[-1] if kind == "ToolMessage"]
        return Turn(events=events, tool_answer="\n".join(answers))

    return _ingest


async def test_a_file_in_the_agents_root_is_ingested_without_a_card(
    ingest: Callable[[str], Awaitable[Turn]],
    home: Path,
    publications: list[RawPublishResult],
    queued_files: list[Path],
) -> None:
    note = home / "notes.md"
    note.write_text(_TEXT, encoding="utf-8")

    turn = await ingest(str(note))

    assert turn.approval_requests == []
    assert [result.written for result in publications] == [True]
    assert len(queued_files) == 1


async def test_a_file_outside_every_zone_waits_for_the_user_and_is_not_ingested(
    ingest: Callable[[str], Awaitable[Turn]],
    tmp_path_factory: pytest.TempPathFactory,
    publications: list[RawPublishResult],
    queued_files: list[Path],
) -> None:
    note = tmp_path_factory.mktemp("elsewhere") / "bill.md"
    note.write_text(_TEXT, encoding="utf-8")

    turn = await ingest(str(note))

    assert [(request["action"], request["reasonCode"]) for request in turn.approval_requests] == [
        ("wiki_ingest_tool", ApprovalReasonCode.PATH_OUTSIDE_ZONES.value)
    ]
    assert publications == []
    assert queued_files == []


async def test_a_file_in_a_forbidden_folder_is_refused_without_a_card(
    ingest: Callable[[str], Awaitable[Turn]],
    publications: list[RawPublishResult],
    queued_files: list[Path],
) -> None:
    turn = await ingest("~/.ssh/id_rsa")

    # The permission engine refuses before the tool runs; a tool that ran would answer that the file is missing.
    assert turn.tool_answer.startswith("Tool execution denied by security policy: Path in forbidden zone")
    assert turn.approval_requests == []
    assert publications == []
    assert queued_files == []


async def test_a_pasted_text_is_ingested_without_a_path_verdict(
    ingest: Callable[[str], Awaitable[Turn]],
    publications: list[RawPublishResult],
    queued_files: list[Path],
) -> None:
    turn = await ingest(_TEXT)

    assert turn.approval_requests == []
    assert [result.written for result in publications] == [True]
    assert len(queued_files) == 1
