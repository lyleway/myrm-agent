"""The trace of a PTC script and the card payload that carries it, typed for the tests that read them.

[INPUT]
- myrm_agent_harness.agent.middlewares.approval.script_card::script_trace (POS: the structured summary of a script, tool by tool, riskiest first)
- myrm_agent_harness.agent.middlewares.approval.script_reading::ScriptReading, read_script (POS: the script a call runs, as the approval stages read it)

[OUTPUT]
- reading_of / trace_of: the reading of a script's source and the trace the card shows for it
- tools_of / names_of / paths_of: the entries of a trace, their tool names and the paths of one entry
- request_of / sent_trace_of: the first action request of an interrupt payload and the trace it carries

[POS]
Pytest-only helper of the tests of the approval card of a PTC script (the trace itself, the card both stages build, the
payload that carries it). A trace is plain data, so each reader asserts the shape it reads and returns it typed.
"""

from __future__ import annotations

from myrm_agent_harness.agent.middlewares.approval.script_card import script_trace
from myrm_agent_harness.agent.middlewares.approval.script_reading import ScriptReading, read_script

_BASH = "bash_code_execute_tool"


def reading_of(command: str) -> ScriptReading:
    """The reading of a script's source; a source that is not a pure script fails the test."""
    reading = read_script(_BASH, {"command": command})
    assert reading is not None
    return reading


def trace_of(command: str) -> dict[str, object]:
    return script_trace(reading_of(command))


def tools_of(trace: dict[str, object]) -> list[dict[str, object]]:
    tools = trace["tools"]
    assert isinstance(tools, list)
    return tools


def names_of(trace: dict[str, object]) -> list[object]:
    return [entry["tool"] for entry in tools_of(trace)]


def paths_of(entry: dict[str, object]) -> list[str]:
    paths = entry["paths"]
    assert isinstance(paths, list)
    return paths


def request_of(payload: dict[str, object]) -> dict[str, object]:
    """The first action request of an interrupt payload."""
    requests = payload["actionRequests"]
    assert isinstance(requests, list)
    assert isinstance(requests[0], dict)
    return requests[0]


def sent_trace_of(request: dict[str, object]) -> dict[str, object]:
    """The trace an action request carries."""
    trace = request["ptc_trace"]
    assert isinstance(trace, dict)
    return trace
