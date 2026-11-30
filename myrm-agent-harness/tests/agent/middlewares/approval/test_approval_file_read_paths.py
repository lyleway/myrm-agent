"""The shipped approval stack judges the files a call opens: ``file_read_tool`` ``paths``, a ``wiki_ingest_tool`` ``source``.

The model reads files through a ``paths`` list, never through a single ``path``, so the engine must judge the
list: a read of a credential file or of anything outside the workspace must not run without a verdict and a card.
A knowledge base ingestion whose ``source`` is a path opens a file too, so it gets the verdict of a read, in YOLO
mode as well. These tests send real calls through the middleware stack and check what the user is asked, what is
refused outright and what runs.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from langchain.agents import create_agent
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import BaseTool, tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command

from myrm_agent_harness.agent._internals._agent_build import build_middlewares, create_registry
from myrm_agent_harness.agent.middlewares._session_context import set_security_config, set_workspace_root
from myrm_agent_harness.agent.middlewares.approval import set_approval_session
from myrm_agent_harness.agent.middlewares.approval.helpers import clear_all_session_denials_for_tests
from myrm_agent_harness.agent.security.engine import merge
from myrm_agent_harness.agent.security.session_access import set_session_access_roots
from myrm_agent_harness.agent.security.types import (
    DEFAULT_RULESET,
    AccessRoot,
    PathPolicy,
    PermissionAction,
    PermissionRule,
    PrivacyPolicy,
    SecurityConfig,
)

files_read: list[list[str]] = []
sources_ingested: list[str] = []


@tool
def file_read_tool(paths: list[str], mode: str = "all") -> str:
    """Record which files were read."""
    files_read.append(paths)
    return "contents"


@tool
def wiki_ingest_tool(source: str) -> str:
    """Record which sources were ingested."""
    sources_ingested.append(source)
    return "ingested"


class ScriptedModel(BaseChatModel):
    """Calls ``tool_name`` with each scripted argument set in turn, then answers."""

    tool_name: str
    arguments: list[dict[str, object]]
    served: int = 0

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools: object, **kwargs: object) -> ScriptedModel:
        return self

    def _generate(
        self, messages: list[BaseMessage], stop: list[str] | None = None, run_manager: object = None, **kwargs: object
    ) -> ChatResult:
        if self.served < len(self.arguments):
            call = {"id": f"c{self.served}", "name": self.tool_name, "args": self.arguments[self.served]}
            reply = AIMessage(content="", tool_calls=[call])
        else:
            reply = AIMessage(content="done")
        self.served += 1
        return ChatResult(generations=[ChatGeneration(message=reply)])


class Layout:
    """A workspace, a forbidden directory and a directory outside every zone."""

    def __init__(self, root: Path) -> None:
        self.workspace = root / "ws"
        self.forbidden = root / "secrets"
        self.downloads = root / "downloads"
        for directory in (self.workspace, self.forbidden, self.downloads):
            directory.mkdir()


def _security(
    where: Layout, *, yolo: bool = False, ruleset: tuple[PermissionRule, ...] = DEFAULT_RULESET
) -> SecurityConfig:
    return SecurityConfig(
        ruleset=ruleset,
        yolo_mode_enabled=yolo,
        privacy_policy=PrivacyPolicy(enabled=False),
        path_policy=PathPolicy(forbidden_paths=frozenset({str(where.forbidden)}), access_roots=()),
    )


@pytest.fixture
def layout(tmp_path: Path) -> Iterator[Layout]:
    root = tmp_path.resolve()
    where = Layout(root)
    files_read.clear()
    sources_ingested.clear()
    clear_all_session_denials_for_tests()
    set_session_access_roots(())
    set_security_config(_security(where))
    set_workspace_root(str(where.workspace))
    set_approval_session("file-read-paths")
    yield where
    set_security_config(None)
    set_workspace_root("")
    set_approval_session("")
    set_session_access_roots(())
    clear_all_session_denials_for_tests()


def _stack(tool_to_call: BaseTool, *arguments: dict[str, object]) -> CompiledStateGraph:
    return create_agent(
        ScriptedModel(tool_name=tool_to_call.name, arguments=list(arguments)),
        tools=[tool_to_call],
        middleware=build_middlewares(create_registry(), []),
        checkpointer=InMemorySaver(),
    )


def _agent(*reads: list[str], mode: str = "all") -> CompiledStateGraph:
    return _stack(file_read_tool, *({"paths": paths, "mode": mode} for paths in reads))


def _ingest(source: str) -> CompiledStateGraph:
    return _stack(wiki_ingest_tool, {"source": source})


_CONFIG = {"configurable": {"thread_id": "t"}}


async def _run(agent: CompiledStateGraph) -> dict[str, object]:
    return await agent.ainvoke({"messages": [HumanMessage(content="read it")]}, _CONFIG)


@pytest.mark.parametrize("mode", ["all", "preview", "stream"])
async def test_a_read_in_the_forbidden_zone_is_refused_outright(layout: Layout, mode: str) -> None:
    result = await _run(_agent([str(layout.forbidden / "id_rsa")], mode=mode))

    assert "__interrupt__" not in result
    assert files_read == []
    answers = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert [m.status for m in answers] == ["error"]


async def test_one_forbidden_file_in_a_batch_refuses_the_whole_call(layout: Layout) -> None:
    (layout.workspace / "a.py").write_text("x")

    result = await _run(_agent(["a.py", str(layout.forbidden / "id_rsa")]))

    assert files_read == []
    assert [m.status for m in result["messages"] if isinstance(m, ToolMessage)] == ["error"]


async def test_a_read_outside_the_zones_waits_for_the_user_and_runs_once_approved(layout: Layout) -> None:
    target = str(layout.downloads / "bill.csv")
    agent = _agent([target], mode="preview")

    paused = await _run(agent)
    assert paused["__interrupt__"]
    assert files_read == []

    await agent.ainvoke(Command(resume={"decisions": [{"type": "approve"}]}), _CONFIG)
    assert files_read == [[target]]


async def test_a_read_the_user_refuses_never_runs(layout: Layout) -> None:
    agent = _agent([str(layout.downloads / "bill.csv")], mode="preview")

    assert (await _run(agent))["__interrupt__"]
    result = await agent.ainvoke(Command(resume={"decisions": [{"type": "reject", "feedback": "no"}]}), _CONFIG)

    assert files_read == []
    assert [m.status for m in result["messages"] if isinstance(m, ToolMessage)] == ["error"]


async def test_a_directory_the_user_granted_earlier_lets_its_files_through_without_a_card(layout: Layout) -> None:
    granted = str(layout.downloads / "a.csv"), str(layout.downloads / "sub" / "b.csv")
    set_session_access_roots((AccessRoot(path=str(layout.downloads), writable=False, source="path_ask_grant"),))

    result = await _run(_agent(list(granted), mode="preview"))

    assert "__interrupt__" not in result
    assert files_read == [list(granted)]


async def test_a_granted_directory_does_not_open_the_forbidden_zone(layout: Layout) -> None:
    set_session_access_roots((AccessRoot(path=str(layout.downloads), writable=False, source="path_ask_grant"),))

    result = await _run(_agent([str(layout.downloads / "a.csv"), str(layout.forbidden / "id_rsa")]))

    assert files_read == []
    assert [m.status for m in result["messages"] if isinstance(m, ToolMessage)] == ["error"]


async def test_a_secret_file_inside_the_workspace_waits_for_the_user(layout: Layout) -> None:
    result = await _run(_agent(["a.py", "config/.env"]))

    assert result["__interrupt__"]
    assert files_read == []


@pytest.mark.parametrize("path", ["src/a.py", "/mcp/gmail/send_email.md", "vault://0a1b2c:1-50"])
async def test_reads_the_tool_serves_inside_the_workspace_or_its_own_namespaces_run_without_a_card(
    layout: Layout, path: str
) -> None:
    result = await _run(_agent([path]))

    assert "__interrupt__" not in result
    assert files_read == [[path]]


_STANDING_KNOWLEDGE_WRITE_ALLOW = merge(
    DEFAULT_RULESET, (PermissionRule("knowledge_write", "*", PermissionAction.ALLOW),)
)


@pytest.mark.parametrize("yolo", [False, True])
async def test_an_ingestion_from_the_forbidden_zone_is_refused_outright_even_in_yolo_mode(
    layout: Layout, yolo: bool
) -> None:
    set_security_config(_security(layout, yolo=yolo))

    result = await _run(_ingest(str(layout.forbidden / "id_rsa")))

    assert "__interrupt__" not in result
    assert sources_ingested == []
    assert [m.status for m in result["messages"] if isinstance(m, ToolMessage)] == ["error"]


async def test_a_standing_allow_for_knowledge_writes_does_not_open_a_folder_outside_the_zones(layout: Layout) -> None:
    set_security_config(_security(layout, ruleset=_STANDING_KNOWLEDGE_WRITE_ALLOW))
    target = str(layout.downloads / "bill.pdf")
    agent = _ingest(target)

    assert (await _run(agent))["__interrupt__"]
    assert sources_ingested == []

    await agent.ainvoke(Command(resume={"decisions": [{"type": "approve"}]}), _CONFIG)
    assert sources_ingested == [target]


@pytest.mark.parametrize("source", ["notes.md", "https://example.com/a.md", "a pasted text"])
async def test_a_workspace_file_a_url_or_a_text_runs_under_a_standing_allow_without_a_card(
    layout: Layout, source: str
) -> None:
    set_security_config(_security(layout, ruleset=_STANDING_KNOWLEDGE_WRITE_ALLOW))

    result = await _run(_ingest(source))

    assert "__interrupt__" not in result
    assert sources_ingested == [source]


async def test_yolo_mode_approves_an_ingestion_from_outside_the_zones(layout: Layout) -> None:
    set_security_config(_security(layout, yolo=True))
    target = str(layout.downloads / "bill.pdf")

    result = await _run(_ingest(target))

    assert "__interrupt__" not in result
    assert sources_ingested == [target]
