"""A tool call from a script carries its arguments to the server whole, however large they are.

Real app, real agent, a real stdio MCP server; only the model is scripted. The script builds the text at run time, so a
megabyte of argument comes from a short script.
"""

from __future__ import annotations

import pytest

from tests.api.agent.ptc_gates.driver import BooksServer, StartGate, ToolCall, run_script
from tests.api.agent.ptc_gates.scripts import built_text_call

_SMALL = 1_000
_LARGE = 1_000_000


def _write(chars: int) -> ToolCall:
    return run_script(built_text_call("write_note", "notes/a.txt", chars))


def _written(chars: int) -> list[dict[str, object]]:
    return [{"tool": "write_note", "path": "notes/a.txt", "chars": chars}]


@pytest.mark.integration
def test_a_large_argument_reaches_the_server_with_the_network_on(start_gate: StartGate, books: BooksServer) -> None:
    """The network is on in the app as shipped, and a large argument arrives whole."""
    run = start_gate("yolo", _write(_LARGE))

    run.ask()

    assert books.calls() == _written(_LARGE)


@pytest.mark.integration
def test_a_small_argument_reaches_the_server_with_the_network_off(start_gate: StartGate, books: BooksServer) -> None:
    """The control of the known defect below: with the network off a call still gets through, so only its size fails."""
    run = start_gate("yolo", _write(_SMALL), network=False)

    run.ask()

    assert books.calls() == _written(_SMALL)


@pytest.mark.integration
@pytest.mark.xfail(
    strict=True,
    reason=(
        "Known defect: with the network off, the sandbox's audit hook refuses the buffered write the event loop makes "
        "once an argument no longer fits the socket at once, so the call fails with a network-blocked error."
    ),
)
def test_a_large_argument_reaches_the_server_with_the_network_off(start_gate: StartGate, books: BooksServer) -> None:
    run = start_gate("yolo", _write(_LARGE), network=False)

    run.ask()

    assert books.calls() == _written(_LARGE)
