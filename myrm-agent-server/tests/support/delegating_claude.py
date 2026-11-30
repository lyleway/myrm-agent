"""A stand-in ``claude`` and the agents that delegate to it, for tests that measure what an external CLI is started with.

[INPUT]
- app.ai_agents.general_agent.external_agents::ExternalAgentsMixin (POS: the two entries into a delegated turn)
- app.services.external_agents.runtime_pool_registry::get_chat_runtime_pool_registry (POS: the chat-scoped pools these agents build and the fixture closes)

[OUTPUT]
- fake_claude: the stand-in, a POSIX shebang script that logs the directory, prompt, resume id and arguments of every start
- delegating_agent: a factory of agents whose only external agent is the stand-in (under its own name, or copied under another program's name to be a CLI the host has no dialect for); the pools it built are closed afterwards
- ENTRIES: the two ways into a delegated turn, as functions of an agent and its tools (the user addresses the agent, the model calls the tool)
- TASK: the text both entries hand the agent

[POS]
The chain is real down to the subprocess: ``ExternalAgentsMixin`` -> ``RuntimePool`` -> ``CliRuntime`` -> the stand-in,
so a test reads what the CLI was given from what the stand-in recorded instead of from a mock of the pool.
Registered globally through ``pytest_plugins`` in ``tests/conftest.py`` (the fixtures are requested by name, never
imported into a test module); the application modules are imported when a test asks for the agent, not at collection.
"""

from __future__ import annotations

import json
import stat
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, TypedDict

import pytest

if TYPE_CHECKING:
    from app.ai_agents.general_agent.external_agents import ExternalAgentsMixin

_FAKE_CLAUDE = """\
#!__PYTHON__
import json, os, sys, uuid

here = os.path.dirname(os.path.abspath(__file__))
prompt = sys.stdin.read()
resume = sys.argv[sys.argv.index("--resume") + 1] if "--resume" in sys.argv else None
with open(os.path.join(here, "calls.jsonl"), "a") as handle:
    handle.write(json.dumps({"cwd": os.getcwd(), "prompt": prompt, "resume": resume, "argv": sys.argv[1:]}) + "\\n")
session_id = resume or str(uuid.uuid4())
print(json.dumps({"type": "system", "subtype": "init", "session_id": session_id}), flush=True)
print(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "ok"}]}}), flush=True)
print(json.dumps({"type": "result", "session_id": session_id}), flush=True)
"""

TASK = "do it"

Entry = Callable[["ExternalAgentsMixin", list[object]], Awaitable[None]]


class Call(TypedDict):
    """One start of the stand-in, as it recorded it."""

    cwd: str
    prompt: str
    resume: str | None
    argv: list[str]


class AgentBuilder(Protocol):
    """Builds an agent whose only external agent is the stand-in; ``chat_id`` puts its pool in the chat's scope."""

    async def __call__(
        self, roots: tuple[str, ...], *, chat_id: str | None = None, program: str = "claude"
    ) -> tuple[ExternalAgentsMixin, list[object]]: ...


@dataclass
class FakeClaude:
    command: Path

    def as_program(self, name: str) -> Path:
        """The stand-in under another program's name: the host knows only ``claude`` by name, so this is any other CLI."""
        copy = self.command.with_name(name)
        if not copy.exists():
            copy.write_bytes(self.command.read_bytes())
            copy.chmod(self.command.stat().st_mode)
        return copy

    def calls(self) -> list[Call]:
        log = self.command.parent / "calls.jsonl"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def only_call(self) -> Call:
        calls = self.calls()
        assert len(calls) == 1, calls
        return calls[0]


@pytest.fixture
def fake_claude(tmp_path: Path) -> FakeClaude:
    command = tmp_path / "bin" / "claude"
    command.parent.mkdir()
    command.write_text(_FAKE_CLAUDE.replace("__PYTHON__", sys.executable))
    command.chmod(command.stat().st_mode | stat.S_IEXEC)
    return FakeClaude(command)


@pytest.fixture
async def delegating_agent(fake_claude: FakeClaude) -> AsyncIterator[AgentBuilder]:
    """A factory of agents whose only external agent is the stand-in; every pool it built is closed afterwards."""
    from app.ai_agents.general_agent.external_agents import ExternalAgentsMixin
    from app.services.external_agents.runtime_pool_registry import get_chat_runtime_pool_registry

    agents: list[ExternalAgentsMixin] = []

    async def build(
        roots: tuple[str, ...], *, chat_id: str | None = None, program: str = "claude"
    ) -> tuple[ExternalAgentsMixin, list[object]]:
        mixin = ExternalAgentsMixin.__new__(ExternalAgentsMixin)
        mixin.external_agents_config = [
            {
                "name": program,
                "type": "cli",
                "command": str(fake_claude.as_program(program)),
                "args": ["-p", "--output-format", "stream-json"],
                "permissionMode": "safe",
                "timeout": 20,
            }
        ]
        mixin.chat_id = chat_id
        mixin._runtime_pool_scope_id = chat_id
        mixin._runtime_pool = None
        mixin._runtime_pool_from_registry = False
        mixin._owned_runtime_pool = None
        mixin.agent_id = "general"
        mixin.locale = "en"
        mixin.quote = None
        mixin.declared_allowed_roots = roots
        tools: list[object] = []
        await mixin._do_setup_external_agents(tools, mount_invoke_acp_agent_tool=True)
        agents.append(mixin)
        return mixin, tools

    yield build
    for mixin in agents:
        if mixin._owned_runtime_pool is not None:
            await mixin._owned_runtime_pool.close_all()
    await get_chat_runtime_pool_registry().close_all()


async def the_user_addresses_the_agent(mixin: ExternalAgentsMixin, _tools: list[object]) -> None:
    async for _ in mixin._direct_delegate_stream("claude", TASK):
        pass


async def the_model_calls_the_tool(_mixin: ExternalAgentsMixin, tools: list[object]) -> None:
    tool = next(t for t in tools if getattr(t, "name", None) == "invoke_acp_agent_tool")
    await tool.ainvoke({"agent_name": "claude", "task": TASK, "mode": "persistent"})  # type: ignore[attr-defined]


ENTRIES: dict[str, Entry] = {"direct": the_user_addresses_the_agent, "tool": the_model_calls_the_tool}
