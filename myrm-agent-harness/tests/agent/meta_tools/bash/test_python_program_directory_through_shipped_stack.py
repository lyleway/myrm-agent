"""The refusal of a Python program behind a ``cd`` reaches the model with its ways out, whichever chain the run has.

On the default chain the replan middleware answers a failed tool call inside the interceptor, and the model reads the
exception's message and not the tool error's hint; without it the model reads the message and the hint. The real bash
tool on a real local executor runs under the shipped middleware stack over a scripted model, so the text asserted here
is the text the model is sent.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from myrm_agent_harness.agent._internals._agent_helpers import reset_all_guards
from myrm_agent_harness.agent.types import EngineParams
from tests.agent.meta_tools.bash.real_stack import real_bash_stack
from tests.support.shipped_graph import BOTH_CHAINS, shipped_agent, shipped_session

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell semantics")

_WRITE_IN_SUB = "cd sub && python3 -c \"open('o.txt', 'w').write('x')\""


@BOTH_CHAINS
async def test_the_model_is_sent_the_ways_out_of_the_refusal_once(tmp_path: Path, engine: EngineParams) -> None:
    (tmp_path / "sub").mkdir()
    async with real_bash_stack(tmp_path) as stack:
        script = [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_1",
                        "name": stack.tool.name,
                        "args": {"command": _WRITE_IN_SUB, "reason": "write a file in sub"},
                    }
                ],
            ),
            AIMessage(content="done"),
        ]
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
