"""ACP agent that goes silent at one step of the start of a turn, the first time it runs.

Run as a subprocess: python tests/toolkits/acp/runtime/acp/_silent_acp_agent.py <step> <state directory>
``<step>`` is ``initialize`` or ``session/new`` (any other word: the agent never goes silent). The first agent to be
asked that step starts a tool process, writes the tool's PID to ``<state directory>/tool.pid`` and ``asked`` to
``<state directory>/asked``, and then reads nothing and answers nothing, like an agent stuck on its login or on starting
its MCP servers. An agent started once ``asked`` exists answers every request, and a prompt with the text ``done``, so
the turn after a stop finds a working agent. Every prompt it receives is appended to ``<state directory>/prompts``.
Stdlib only: the framing is one JSON-RPC message per line.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path


def _send(message: dict[str, object]) -> None:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def _reply(request: dict[str, object], result: dict[str, object]) -> None:
    _send({"jsonrpc": "2.0", "id": request["id"], "result": result})


def _go_silent(state: Path) -> None:
    tool = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
    (state / "tool.pid").write_text(str(tool.pid), encoding="utf-8")
    (state / "asked").write_text("asked", encoding="utf-8")
    time.sleep(300)


def main() -> None:
    step, state = sys.argv[1], Path(sys.argv[2])
    for line in sys.stdin:
        request = json.loads(line)
        method = request.get("method")
        if method == step and not (state / "asked").exists():
            _go_silent(state)
            return
        if method == "initialize":
            _reply(request, {"protocolVersion": 1, "agentCapabilities": {}})
        elif method == "session/new":
            _reply(request, {"sessionId": "silent-1"})
        elif method == "session/prompt":
            with (state / "prompts").open("a", encoding="utf-8") as prompts:
                prompts.write(json.dumps(request["params"]) + "\n")
            update = {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "done"}}
            _send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": "silent-1", "update": update}})
            _reply(request, {"stopReason": "end_turn"})


if __name__ == "__main__":
    main()
