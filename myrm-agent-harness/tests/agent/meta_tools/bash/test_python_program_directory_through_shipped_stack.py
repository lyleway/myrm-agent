"""The refusal of a Python program behind a ``cd`` reaches the model with its ways out, whichever chain the run has.

On the default chain the replan middleware answers a failed tool call inside the interceptor, and the model reads the
exception's message and not the tool error's hint; without it the model reads the message and the hint. The real bash
tool on a real local executor runs under the shipped middleware stack over a scripted model, so the text asserted here
is the text the model is sent. With approvals on, the refusal follows the person's approval of the refused command and
the way out is asked about like any other command.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from myrm_agent_harness.agent._internals._agent_helpers import reset_all_guards
from myrm_agent_harness.agent.middlewares._session_context import set_security_config
from myrm_agent_harness.agent.middlewares.approval import set_approval_session
from myrm_agent_harness.agent.middlewares.approval.helpers import clear_all_session_denials_for_tests
from myrm_agent_harness.agent.security.types import PrivacyPolicy, SecurityConfig
from myrm_agent_harness.agent.types import EngineParams
from tests.agent.meta_tools.bash.real_stack import RealBashStack, real_bash_stack
from tests.support.shipped_graph import BOTH_CHAINS, shipped_agent, shipped_session

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell semantics")

_WRITE_IN_SUB = "cd sub && python3 -c \"open('o.txt', 'w').write('x')\""
_WRITE_IN_SUB_FROM_THE_PROGRAM = "python3 -c \"import os; os.chdir('sub'); open('o.txt', 'w').write('x')\""
_APPROVE = {"decisions": [{"type": "approve"}]}


def _bash_turn(stack: RealBashStack, call_id: str, command: str) -> AIMessage:
    """The model's message that runs *command* in the shell."""
    return AIMessage(
        content="",
        tool_calls=[{"id": call_id, "name": stack.tool.name, "args": {"command": command, "reason": "write in sub"}}],
    )


@pytest.fixture
def approval_session() -> Iterator[None]:
    clear_all_session_denials_for_tests()
    set_approval_session("python-after-cd")
    yield
    set_approval_session("")
    clear_all_session_denials_for_tests()


@BOTH_CHAINS
async def test_the_model_is_sent_the_ways_out_of_the_refusal_once(tmp_path: Path, engine: EngineParams) -> None:
    (tmp_path / "sub").mkdir()
    async with real_bash_stack(tmp_path) as stack:
        script = [_bash_turn(stack, "call_1", _WRITE_IN_SUB), AIMessage(content="done")]
        reset_all_guards()
        with shipped_session(tmp_path):
            model, agent = shipped_agent(script, [stack.tool], engine=engine)
            await agent.ainvoke({"messages": [HumanMessage(content="go")]}, {**stack.config, "recursion_limit": 100})

    sent = [text for kind, text in model.calls[1] if kind == "ToolMessage"]
    assert len(sent) == 1
    assert "cannot run after `cd sub`" in sent[0]
    assert "os.chdir(" in sent[0]
    assert sent[0].count("cd <dir> && python3 <file>.py") == 1
    assert not (tmp_path / "o.txt").exists()
    assert not (tmp_path / "sub" / "o.txt").exists()


@BOTH_CHAINS
@pytest.mark.usefixtures("approval_session")
async def test_with_approvals_on_the_refusal_follows_the_first_card_and_the_way_out_asks_again(
    tmp_path: Path, engine: EngineParams
) -> None:
    (tmp_path / "sub").mkdir()
    async with real_bash_stack(tmp_path) as stack:
        script = [
            _bash_turn(stack, "call_1", _WRITE_IN_SUB),
            _bash_turn(stack, "call_2", _WRITE_IN_SUB_FROM_THE_PROGRAM),
            AIMessage(content="done"),
        ]
        run: RunnableConfig = {
            "configurable": {**stack.config["configurable"], "thread_id": "python-after-cd"},
            "recursion_limit": 100,
        }
        reset_all_guards()
        with shipped_session(tmp_path):
            set_security_config(SecurityConfig(yolo_mode_enabled=False, privacy_policy=PrivacyPolicy(enabled=False)))
            model, agent = shipped_agent(script, [stack.tool], engine=engine, checkpointer=InMemorySaver())
            first_card = await agent.ainvoke({"messages": [HumanMessage(content="go")]}, run)
            second_card = await agent.ainvoke(Command(resume=_APPROVE), run)
            finished = await agent.ainvoke(Command(resume=_APPROVE), run)

    assert first_card["__interrupt__"], "the command waits for the person before anything judges it"
    assert not [m for m in first_card["messages"] if isinstance(m, ToolMessage)]
    sent = [text for kind, text in model.calls[1] if kind == "ToolMessage"]
    assert len(sent) == 1
    assert "cannot run after `cd sub`" in sent[0]
    assert second_card["__interrupt__"], "the way out is a command like any other, and it asks"
    answers = [m for m in finished["messages"] if isinstance(m, ToolMessage)]
    assert [m.status for m in answers] == ["error", "success"]
    assert (tmp_path / "sub" / "o.txt").read_text(encoding="utf-8") == "x"
    assert not (tmp_path / "o.txt").exists()
